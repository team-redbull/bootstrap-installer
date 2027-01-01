# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

Automated OpenShift UPI cluster provisioner for disconnected (airgap) vSphere environments. A single command takes a cluster YAML and produces a running OCP cluster — no internet access required at runtime. OCP version (`openshift_version`) and network plugin (`cni`: OVN-Kubernetes or Cilium) are config-driven per site/cluster; the image carries one `openshift-install-<version>` binary per release, so switching needs no rebuild or code change. See `docs/VERSIONS_AND_CNI.md`.

## Running the Tool

```bash
pip install -r requirements.txt

# Full bootstrap
python3 bootstrap.py --config config/clusters/<name>.yaml

# Generate configs only (no VMs, useful for reviewing)
python3 bootstrap.py --config config/clusters/<name>.yaml --skip-terraform

# Rerun Terraform only (ignition already exists)
python3 bootstrap.py --config config/clusters/<name>.yaml --skip-ignition

# Destroy a cluster
python3 bootstrap.py --config config/clusters/<name>.yaml --destroy
```

Required env var (name defined in site profile as `vcenter_password_env`):
```bash
export VSPHERE_PASSWORD="..."
```

## Checks

CI (`.github/workflows/checks.yml`) fails on unused code or dependencies. Run it before pushing (README, "Checks"):
```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q tests
ruff check --select F401,F841 . && vulture bootstrap.py ocp_bootstrap && deptry .
```
The image workflow then runs `tests/in_image.py` inside the built image, with installers from outside it: every release × both network plugins up to the ignition configs, the VM network file (`vsphere/vm/tests/`), the DNS commands.

## Image

`.github/workflows/image.yml` builds the image (linux/amd64) and pushes `ghcr.io/team-redbull/bootstrap-installer:<short sha>` and `:latest` on every push to `main`; a pull request only builds it. `scripts/fetch_binaries.sh <ocp-version>...` first puts the binaries the Dockerfile copies in place (`bin/oc`, `bin/helm`, the terraform zip), and `installers/openshift-install-<major.minor>` for the image's test, each checked against its published sha256. **The image carries no `openshift-install`** (1.3 GB for three releases, and a new image for each new one): a run takes it from the site's mirror. The workflow's `OCP_VERSIONS` are the releases it tests, equal to `RELEASES` in `release.py`.

## Architecture

### Execution flow (`ocp_bootstrap/cli.py`)

`main()` builds a `ClusterCtx` dataclass then calls these phases in order:

0. **`_run_release`** — the release `openshift_version` names (a configured `openshift_install_bin` says its own), picks the RHCOS template, refuses a config that cannot install it (mirrors, Cilium's registry). Then **`_run_installer`** takes that release's `openshift-install` from the mirror, before anything is allocated
1. **`_run_network`** — allocates a VLAN via HTTP API (if `segment` not set) and calculates all IPs from offsets
2. **`_run_templates`** — renders Jinja2 templates into the cluster output dir
3. **`_run_ignition`** — calls `openshift-install` to generate manifests, injects the network plugin's (OVN: its MTU and `v4InternalSubnet`; Cilium: the rendered chart) and every cluster's own (`manifests.py`: `inject_chrony_configs`, Argo CD's ServiceAccount), then generates ignition configs
4. **`_log_ingress_records`** — prints the ingress records (`avi`, `ingress`, `*.apps`) that must exist and are made outside this tool
5. **`_run_terraform`** — runs `terraform init/apply` to provision VMs; then calls `_run_csr` (which ends with taking the bootstrap's address out of `api`/`api-int`) and `_run_argocd`

Each phase is a standalone `_run_X` function. To add a phase: write `_run_X`, add one call in `main()`.

### Config merge (`ocp_bootstrap/site.py`)

Three-layer merge (each overrides the one above):
```
config/defaults.yaml
  + config/sites/<site>.yaml
    + config/clusters/<cluster>.yaml   (all keys except cluster_name/site)
```
Keys ending in `_env` are resolved to environment variables at load time (e.g., `vcenter_password_env: VSPHERE_PASSWORD` → reads `$VSPHERE_PASSWORD`).

### Key modules

| Module | Responsibility |
|---|---|
| `cli.py` | Arg parsing, `ClusterCtx` dataclass, phase orchestration |
| `constants.py` | All path constants (auto-resolved from repo root) |
| `network.py` | VLAN Manager API call + IP calculation from offsets |
| `renderer.py` | Jinja2 context building + template rendering |
| `site.py` | Three-layer config merge + `_env` key resolution |
| `release.py` | OpenShift version → exact release, RHCOS template, image source and mirror |
| `cni.py` | Network plugin manifests: OVN's join subnet, or Cilium rendered with `helm template` |
| `manifests.py` | What every cluster gets besides the release's manifests: a chrony MachineConfig per role (into `openshift/`), Argo CD's `argocd-manager` account (into `manifests/`, one object per file, in order) |
| `installer.py` | `openshift-install`: taken from the mirror (`fetch_installer`), then manifests and ignition |
| `terraform.py` | `terraform init/plan/apply/destroy` with per-cluster state; refuses a saved plan that deletes or replaces anything but a DNS record (`--allow-replace`) |
| `port_group.py` | pyVmomi: the port group of the site's switch whose name ends in `vm_network` |
| `dns.py` | Removes the bootstrap's address from `api`/`api-int` with `nsupdate`; names the ingress records |
| `csr.py` | CSR approval polling loop |
| `argocd.py` | ArgoCD hub cluster registration via kube API (no CLI needed) |
| `utils.py` | `run_cmd()`, `setup_logging()`, `validate_prerequisites()` |
| `validate_inputs.py` | Fail-fast checks for required config files + vSphere tag guard, before any phase runs |
| `vsphere_check.py` | vCenter REST tagging API client — backs the tag guard (no Terraform equivalent exists) |

### Terraform (`vsphere/`)

Root module with three child modules: `vm/` (all node types), `dns_a_record/` (node A+PTR records), `api_a_record/` (api/api-int records). Per-cluster state is isolated via `-state=clusters/<name>/terraform.tfstate`. Providers are committed in `vsphere/providers/` — no registry access needed. At runtime, `terraform.py` writes a temporary `filesystem_mirror` CLI config and sets `TF_CLI_CONFIG_FILE`.

### Cluster output (`clusters/<name>/`)

Each cluster writes its artifacts here. Terraform state and rendered configs are git-tracked; `auth/` (kubeconfig) and `*.log` files are gitignored.

## Important Constraints

- **The VMs' network is a NetworkManager keyfile, never ifcfg.** RHCOS 10 (OpenShift 5) ignores ifcfg files, and RHCOS takes one as "the network is configured" and drops the working `network-kargs`: the node boots without a network.
- **`openshift-install` comes only from the site's `image_mirrors`** (`ctx.site_mirrors`), never from the cluster config's: the run executes it next to the vCenter password, and create-upi-cluster lets a request set the cluster's `image_mirrors`.
- **`openshift-install` is extracted by digest, under quay.io's name.** `oc` ignores `--idms-file` for a tag, so the mirror is asked for the digest first. And `oc` writes the name it was given into the binary: with the mirror's name, the clusters would install the release under that name, which the nodes' signature policy does not cover.
- **Never log `helm template`'s output:** it holds Hubble's private keys. `run_cmd` logs what it captures when given a logger.
- **`local-exec` runs under the image's `sh` (dash):** no `echo -e`, use `printf`.
- **Binary validation runs before any provisioning.** `validate_prerequisites()` checks `terraform`, `oc` and a configured `openshift_install_bin` (only what's actually needed based on flags) and exits immediately if any are missing.
- **Input validation runs right after** (non-destroy runs only). `validate_inputs()` checks required files exist and (if configured) that `vsphere_cluster` carries the required tag — exits before `_run_network` so nothing is allocated on a doomed run. See `docs/CONFIGURATION.md`.
- **All container config lives in exactly one place: `config/`.** Fixed filenames (`pull-secret.json`, `ssh-public-key.pub`, `additional-trust-bundle.pem`), no site-profile path overrides, no env-var fallbacks for any of them — see `ocp_bootstrap/constants.py`. The only environment variable used at runtime is the vCenter password (`VSPHERE_PASSWORD` by default, name configurable via `vcenter_password_env`).
- **Cluster name limit:** 27 chars, alphanumeric + hyphens only, no leading/trailing hyphen.
- **Terraform state is per-cluster** — destroying one cluster never affects others.
- **`compute_ip_offsets: []`** by default means no compute nodes; infra nodes handle all workloads.
- **No VIPs, no load balancer** — DNS round-robin across all control plane IPs for `api`/`api-int`, and all infra IPs for `avi`, which `ingress` and then `*.apps` are CNAMEs to.
- **No dependency on the hub's services.** The tool must bring a cluster up on any network. So the ingress records and the DHCP scope, which are made through the hub's APIs, belong to the `create-upi-cluster` workflow and never come back here. `--skip-dns` is kept, without effect, for the workers that still pass it.
- **The bootstrap's DNS records are removed only after `kube-system/bootstrap` says `complete`,** and a failure there never fails the run: the cluster is installed.
- **Sensitive files not committed:** `config/pull-secret.json`, `config/ssh-public-key.pub`, `config/additional-trust-bundle.pem`.
