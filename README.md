# ocp-bootstrap

Automated OpenShift UPI cluster provisioning on vSphere for disconnected (airgap) environments: OpenShift 4.20, 4.22 or 5.0, with OVN-Kubernetes or Cilium ([docs/VERSIONS_AND_CNI.md](docs/VERSIONS_AND_CNI.md)).

Replaces a multi-hour manual process with a single command: cluster config YAML in → running cluster out.

---

## What It Does

```
Cluster YAML
     │
     ▼
Three-layer config merge          VLAN Manager (optional)
defaults.yaml                          │
  + sites/<site>.yaml    ──────────────┤
  + clusters/<name>.yaml              segment / VLAN ID
     │                                 │
     ▼                                 ▼
  IP Calculation    ──────────>   Template Rendering
  (.1-.3 infra                   install-config.yaml
   .4-.6 control plane           terraform.tfvars
   .7    bootstrap               the network plugin's input
   .254  gateway)
     │
     ├──> your mirror         (openshift-install of the release to install)
     │
     ├──> openshift-install   (manifests → inject the network plugin's → ignition)
     │
     ├──> Terraform           (provision VMs + api/api-int DNS via exec provisioner)
     │
     ├──> CSR approval loop   (auto-approve until all nodes Ready)
     │
     ├──> nsupdate            (take the bootstrap out of api/api-int, once its job is done)
     │
     └──> ArgoCD registration (optional — register spoke into hub ArgoCD)
```

**DNS topology — no VIPs, no load balancer required:**

| Record                       | Resolves to                                     | Made by |
| ---------------------------- | ----------------------------------------------- | ------- |
| `api.<cluster>.<domain>`     | All 3 control plane IPs (round-robin A records) | this tool |
| `api-int.<cluster>.<domain>` | All 3 control plane IPs (round-robin A records) | this tool |
| `avi.<cluster>.<domain>`     | All 3 infra node IPs (round-robin A records)    | you, or `create-upi-cluster` |
| `ingress.<cluster>.<domain>` | CNAME to `avi.<cluster>.<domain>`               | you, or `create-upi-cluster` |
| `*.apps.<cluster>.<domain>`  | CNAME to `ingress.<cluster>.<domain>`           | you, or `create-upi-cluster` |

This tool needs nothing but the DNS server for its own records (`nsupdate`). The three records of the ingress are
made outside it: the `create-upi-cluster` workflow makes them through the DNS API. If you run this tool by hand, make
them yourself before the CSR loop ends, because the cluster does not become Available without `*.apps`. The run
prints them with their addresses.

While the cluster installs, `api` and `api-int` also have the bootstrap's address. When the bootstrap is done (the
cluster's ConfigMap `kube-system/bootstrap` says `complete`), the run removes that address. If it cannot, it prints the
`nsupdate` command to run by hand and still ends well. It does not delete the bootstrap VM. The records' TTL is one
day, so a resolver that cached the old answer may keep it until then.

---

## Prerequisites

| Tool                     | Purpose                                            |
| ------------------------ | -------------------------------------------------- |
| Python 3.10+             | Run this tool                                      |
| The release in your mirror | `openshift-install` is taken from it, with `oc`   |
| `helm`                   | Render Cilium (only with `cni: Cilium`)            |
| `terraform` ≥ 1.0        | Provision vSphere VMs                              |
| `nsupdate`               | The nodes' and the API's DNS records |
| `oc` CLI                 | `openshift-install` from the mirror; CSR approval loop; ArgoCD hub cluster registration |

The tool validates all required binaries at startup before any provisioning work begins.

---

## Installation

### 1. Clone and install Python dependencies

```bash
git clone <repo-url>
cd bootstrap-installer
git lfs pull          # download pre-committed binaries from utils_bin/
pip install -r requirements.txt
```

Python packages required (`requirements.txt`):

| Package    | Version  | Purpose                        |
| ---------- | -------- | ------------------------------ |
| `PyYAML`   | ≥ 6.0    | Config file parsing            |
| `Jinja2`   | ≥ 3.1    | Template rendering             |
| `requests` | ≥ 2.31   | VLAN Manager calls             |

### 2. Install binaries

Pre-built binaries for the target Linux environment are committed under `utils_bin/` (tracked with Git LFS):

| File                                    | Binary       | Version      |
| --------------------------------------- | ------------ | ------------ |
| `utils_bin/terraform_*_linux_amd64.zip` | `terraform`  | see filename |

No `argocd` CLI is needed: ArgoCD hub registration runs through `oc`.

Copy or symlink these to a directory on your `PATH` on the machine running the bootstrap tool (typically the bastion host):

```bash
# Terraform — extract the zip
unzip utils_bin/terraform_*_linux_amd64.zip -d /usr/local/bin/
chmod +x /usr/local/bin/terraform
```

`oc` must be obtained separately from your Red Hat mirror and placed on `PATH`. `openshift-install` comes from the release in your mirror, on every run ([docs/VERSIONS_AND_CNI.md](docs/VERSIONS_AND_CNI.md)).

### 3. Terraform providers

Terraform providers (`vmware/vsphere`, `community-terraform-providers/ignition`, `hashicorp/null`) are **pre-downloaded** into `vsphere/providers/` and committed to this repo. No internet access is needed — `terraform init` will use the committed local providers automatically.

---

## Configuration

The tool uses a **three-layer merge** — each layer overrides the one above it:

```
config/defaults.yaml                   ← global defaults (sizing, offsets, tool paths)
  └── config/sites/<site>.yaml         ← per-site (vcenter, vSphere topology, DNS servers)
        └── config/clusters/<name>.yaml  ← per-cluster (name, segment, port group)
```

### 1. Global defaults — `config/defaults.yaml`

Shared across all sites. Update this file with your environment's actual values before first use. Key values:

```yaml
# IP layout
gateway_offset: 254
infra_ip_offsets: [1, 2, 3]
control_plane_ip_offsets: [4, 5, 6]
bootstrap_ip_offset: 7
compute_ip_offsets: []         # empty = no compute nodes; e.g. [8, 9, 10] to add 3

# VM sizing
control_plane_num_cpus: 8
control_plane_memory: 24576   # MB
infra_num_cpus: 8
infra_memory: 32768           # MB

# Mirror registry (one entry per source; override per site/cluster if needed)
image_mirrors:
  - source: quay.io/openshift-release-dev/ocp-release
    mirror: mirror.registry.example.local:5000/openshift/release
  - source: quay.io/openshift-release-dev/ocp-v4.0-art-dev
    mirror: mirror.registry.example.local:5000/openshift/release
  - source: quay.io/openshift-release-dev/ocp-v5.0-art-dev     # OpenShift 5
    mirror: mirror.registry.example.local:5000/openshift/release
  - source: registry.redhat.io
    mirror: mirror.registry.example.local:5000

# APIs
vlan_manager_url: http://vlan-manager.example.local:8000
```

### 2. Site profile — `config/sites/<site>.yaml`

Contains only what differs per physical site — vSphere topology and local network. Everything else (mirrors, APIs, sizing) is inherited from `defaults.yaml`. See `config/sites/site-a.yaml` as a reference:

```yaml
site_name: site-a

# vSphere
vcenter: vcenter.site-a.example.local
vcenter_user: administrator@vsphere.local
vcenter_password_env: VSPHERE_PASSWORD   # reads $VSPHERE_PASSWORD at runtime
datacenter: DC-SiteA
vsphere_cluster: Cluster-Prod-01
vsphere_datastore_cluster: DSC-Prod-SiteA
vsphere_dvs_name: DVS-Prod-SiteA
vsphere_folder: /DC-SiteA/vm/OCP-Clusters
vm_templates:                            # RHCOS template per OpenShift version
  "4.20": rhcos-420
  "5.0": rhcos-500

# DNS / network
base_domain: ocp.example.local
search_domain: example.local
dns_servers:
  - 10.100.0.10
  - 10.100.0.11

# Override image_mirrors or vlan_manager_url here
# only if this site uses different endpoints than the defaults.
```

#### vSphere tag guard

Off by default. A site that marks the compute clusters this tool may use with a
vSphere tag names it in its profile:

```yaml
vsphere_required_tag_category: "automation"
vsphere_required_tag_name: "allowed"
```

Bootstrap then aborts (before Terraform runs, via a vCenter REST API
check) unless `vsphere_cluster` (the compute cluster named in the site
profile, e.g. `Cluster-Prod-01` above) carries that tag.

### 3. Cluster config — `config/clusters/<cluster>.yaml`

One file per cluster. See `config/clusters/example-cluster.yaml` for a full reference:

```yaml
cluster_name: my-cluster-01
site: site-a

# Set segment+vlan_id directly, or omit both to auto-allocate via VLAN Manager
segment: 10.0.5.0/24
vlan_id: 105

# vSphere port group for this cluster's VMs: its name, or the end of it. An ACI port group
# "tenant|app|EPG105" is found by "EPG105"
vm_network: VLAN105-OCP

# Optional: version and network plugin (docs/VERSIONS_AND_CNI.md)
# openshift_version: "5.0"          # or exactly, "5.0.7"; in quotes; default "4.20"
# cni: Cilium                       # default OVNKubernetes

# Optional: compute nodes (workers — infra nodes handle all workloads by default)
# compute_ip_offsets: [8, 9, 10]   # 3 compute nodes at .8, .9, .10

# Optional: ArgoCD hub registration (see section below)
# argocd_hub_api_url: https://api.hub-cluster.example.com:6443
# argocd_hub_token: <sa-token>

# Any key from defaults.yaml or the site profile can be overridden here
# control_plane_memory: 32768
```

### Sensitive files (never committed)

Place these in `config/` before running — see
[docs/CONFIGURATION.md](docs/CONFIGURATION.md) for the full picture (fixed
paths, what each file looks like, the one env var):

| File                                  | Required | Description                              |
| ------------------------------------- | -------- | ----------------------------------------- |
| `config/pull-secret.json`             | yes      | Red Hat / mirror registry pull secret     |
| `config/ssh-public-key.pub`           | yes      | SSH public key baked into ignition        |
| `config/additional-trust-bundle.pem`  | no       | CA certificate for your mirror registry   |

Set the vCenter password as an environment variable (name must match `vcenter_password_env` in the site profile) — the only input that isn't a file under `config/`:

```bash
export VSPHERE_PASSWORD="your-vcenter-password"
```

---

## Usage

```bash
# Full bootstrap — ignition + Terraform + CSR approval (+ ArgoCD if configured)
python3 bootstrap.py --config config/clusters/my-cluster-01.yaml

# Generate configs only, no Terraform (dry-run / review)
python3 bootstrap.py --config config/clusters/my-cluster-01.yaml --skip-terraform

# Re-run Terraform only (ignition already exists)
python3 bootstrap.py --config config/clusters/my-cluster-01.yaml --skip-ignition

# Use a custom output directory
python3 bootstrap.py --config config/clusters/my-cluster-01.yaml --work-dir /tmp/ocp-dry-run

# Destroy a previously provisioned cluster
python3 bootstrap.py --config config/clusters/my-cluster-01.yaml --destroy

# Apply a plan that deletes or replaces VMs (docs/CONFIGURATION.md, "What terraform may replace")
python3 bootstrap.py --config config/clusters/my-cluster-01.yaml --skip-ignition --allow-replace

# Extend the CSR approval window to 60 minutes
python3 bootstrap.py --config config/clusters/my-cluster-01.yaml --csr-timeout 60

# Skip ArgoCD registration even if configured in the cluster YAML
python3 bootstrap.py --config config/clusters/my-cluster-01.yaml --skip-argocd
```

Run `python3 bootstrap.py --help` for the full reference.

---

## ArgoCD Hub Registration

When `argocd_hub_api_url` is set in the cluster config, the bootstrap tool automatically registers the newly provisioned spoke cluster into ArgoCD on the hub after the cluster is Available. No `argocd` CLI is required.

**How it works:**

1. Every install creates the `argocd-manager` ServiceAccount in `kube-system`, with a non-expiring
   token Secret and `cluster-admin` (`templates/argocd-serviceaccount.yaml`), also when this step is off.
   To add the cluster to a hub by hand: `oc -n kube-system get secret argocd-manager-token`
2. This step applies the same file again, for a cluster installed before that
3. Waits for the token
4. Applies an ArgoCD cluster Secret to the hub cluster's ArgoCD namespace

The cluster Secret uses the `argocd.argoproj.io/secret-type: cluster` label — ArgoCD watches for these and automatically adds the cluster to its inventory (no project name needed; projects are separate from cluster registration).

**Cluster config fields:**

```yaml
# Required
argocd_hub_api_url: https://api.hub-cluster.example.com:6443

# Token — use one of:
argocd_hub_token: <sa-token-plain-text>      # plain text in YAML (fine for private/disconnected repos)
argocd_hub_token_env: HUB_CLUSTER_SA_TOKEN   # env var name (alternative)

# Optional
argocd_namespace: argocd          # default: argocd
argocd_insecure_skip_tls: false   # default: false
```

The hub token must belong to a ServiceAccount with permission to create Secrets in the ArgoCD namespace (typically a `cluster-admin` SA on the hub).

**Skip flag:** `--skip-argocd` skips this step even if configured.

---

## Checks

CI (`.github/workflows/checks.yml`, on every pull request and every push to `main`) fails on unused code: an unused import or local variable (ruff F401/F841), an unused function, class, method or attribute (vulture), and a package `requirements.txt` declares that nothing imports, or an import it does not declare (deptry). Run the same before pushing:

```bash
pip install -r requirements.txt -r requirements-dev.txt   # deptry reads the installed packages
python -m pytest -q tests
ruff check --select F401,F841 . && vulture bootstrap.py ocp_bootstrap && deptry .
```

The image build tests the image itself (`tests/in_image.py`): every OpenShift version in it, with both network plugins, up to the ignition configs. To run it on an image you built:

```bash
docker run --rm --network none -v "$PWD/tests/in_image.py:/tests/in_image.py:ro" \
  --entrypoint python3 bootstrap-installer:<tag> /tests/in_image.py
```

Fix a finding by deleting what is unused; code reached in a way vulture cannot see (by name, from a template) goes in `ignore_names` under `[tool.vulture]` in a `pyproject.toml`, with the reason. The tools are pinned exactly in `requirements-dev.txt`, since a new release can report new findings on unchanged code.

---

## Project Structure

```
bootstrap-installer/
├── .github/workflows/checks.yml      # CI: unused code (see Checks)
├── bootstrap.py                      # Entrypoint
├── cilium/                           # Cilium's Helm chart
├── requirements.txt
├── requirements-dev.txt              # Check tools, pinned (not in the image)
├── clusters/                         # Cluster output (default work dir — git-tracked)
│   └── <cluster-name>/
│       ├── auth/                     # kubeconfig, kubeadmin-password (gitignored)
│       ├── ignition/                 # bootstrap.ign, master.ign, worker.ign
│       ├── terraform.tfstate         # Per-cluster Terraform state (tracked)
│       ├── terraform.tfvars          # Generated Terraform variables
│       ├── install-config.yaml.backup
│       ├── cluster-context.yaml      # Full rendered context
│       └── <name>-bootstrap.log      # Execution log (gitignored)
├── config/
│   ├── defaults.yaml                 # Global defaults (committed)
│   ├── sites/
│   │   └── <site>.yaml               # Site profile — create one per site
│   └── clusters/
│       ├── example-cluster.yaml      # Reference example
│       └── <cluster>.yaml            # Your cluster configs (one per cluster)
├── ocp_bootstrap/                    # Python package
│   ├── cli.py                        # Argument parsing + orchestration
│   ├── constants.py                  # Path constants (auto-resolved from repo root)
│   ├── network.py                    # VLAN allocation + IP calculation
│   ├── renderer.py                   # Jinja2 template rendering
│   ├── site.py                       # Three-layer config merge
│   ├── release.py                    # OpenShift version: release, RHCOS template, mirrors
│   ├── cni.py                        # Network plugin: OVN-Kubernetes or Cilium manifests
│   ├── manifests.py                  # Every cluster's: chrony MachineConfigs, Argo CD's ServiceAccount
│   ├── installer.py                  # openshift-install: from the mirror, and its wrapper
│   ├── terraform.py                  # Terraform init/plan/apply/destroy; refuses a plan that replaces a VM
│   ├── dns.py                        # Takes the bootstrap out of api/api-int; names the ingress records
│   ├── csr.py                        # CSR approval loop
│   ├── argocd.py                     # ArgoCD hub cluster registration
│   └── utils.py                      # Logging, run_cmd, validate_prerequisites
├── templates/
│   ├── install-config.yaml.j2        # OpenShift install config
│   ├── cilium-values.yaml.j2         # Cilium's Helm values
│   ├── terraform.tfvars.j2           # Terraform input variables
│   ├── ovn-mtu-configuration.yaml.j2 # OVN-Kubernetes: the pods' MTU and v4InternalSubnet
│   ├── chrony.conf.j2                # /etc/chrony.conf of masters and workers
│   └── argocd-serviceaccount.yaml    # argocd-manager: ServiceAccount, token, cluster-admin binding
└── vsphere/                          # Terraform root module
    ├── main.tf                       # VMs, folder, resource pool, DNS modules
    ├── variables.tf
    ├── versions.tf
    ├── .terraform.lock.hcl           # Committed — pins provider versions
    ├── providers/                    # Pre-downloaded provider zips (committed)
    │   └── registry.terraform.io/
    │       ├── vmware/vsphere/
    │       ├── community-terraform-providers/ignition/
    │       └── hashicorp/null/
    ├── vm/                           # Reusable VM module (bootstrap, control plane, infra, compute)
    ├── dns_a_record/                 # Node A + PTR record module
    └── api_a_record/                 # api / api-int A record module
```

---

## IP Allocation

From a `/24` segment (e.g. `10.0.5.0/24`) the default offsets produce:

| IP                   | Role                                         |
| -------------------- | -------------------------------------------- |
| 10.0.5.1 - 10.0.5.3 | Infra nodes (`*.apps` ingress)                |
| 10.0.5.4 - 10.0.5.6 | Control plane (`api` / `api-int`)             |
| 10.0.5.7             | Bootstrap (temporary, removed after install) |
| 10.0.5.8+            | Compute nodes (optional, empty by default)   |
| 10.0.5.254           | Gateway                                      |

Override `infra_ip_offsets`, `control_plane_ip_offsets`, `bootstrap_ip_offset`, `compute_ip_offsets`, and `gateway_offset` in `defaults.yaml` or the site profile to change the layout.

---

## Cluster State & Multi-Cluster Operations

Cluster artifacts are written to `clusters/<cluster-name>/` inside this repo (the default work dir). This means cluster state — Terraform state, ignition configs, rendered configs — survives across machines via `git push`/`git clone`.

Credentials (`auth/`) and logs are gitignored. Everything else is tracked.

**Per-cluster Terraform state isolation:** each cluster's `terraform.tfstate` lives at `clusters/<name>/terraform.tfstate`. All Terraform commands pass `-state=<cluster-specific-path>`, so destroying one cluster never affects others.

```bash
# Create cluster A and cluster B independently
python3 bootstrap.py --config config/clusters/cluster-a.yaml
python3 bootstrap.py --config config/clusters/cluster-b.yaml

# Destroy only cluster B — cluster A is untouched
python3 bootstrap.py --config config/clusters/cluster-b.yaml --destroy
```

---

## Airgap / Disconnected Operation

This repo is designed to run with **zero internet access** after cloning:

- **Terraform providers** are committed in `vsphere/providers/` as packed zips for `linux_amd64` (generated with `terraform providers mirror`)
- At runtime the bootstrap tool writes a temporary `filesystem_mirror` Terraform CLI config and sets `TF_CLI_CONFIG_FILE` — `terraform init` reads providers locally, no registry calls are made
- **Container image mirrors** are configured per site via `image_mirrors` in the site profile and rendered into `install-config.yaml`

To update providers when a new version is released (run on a connected machine, then commit):

```bash
cd vsphere/
terraform providers mirror -platform=linux_amd64 providers/
git add providers/ .terraform.lock.hcl
git commit -m "Update Terraform providers to <version>"
```

---

## Running with Docker (Recommended for Airgap)

Packaging as a container image bundles Python, all binaries, and Terraform providers into a single transferable artifact — no manual dependency installation on the bastion host.

### Prebuilt image (CI)

Every push to `main` builds and pushes `ghcr.io/team-redbull/bootstrap-installer:<short sha>` and `:latest` (`.github/workflows/image.yml`, linux/amd64). Mirror that image instead of building one; the job summary of each run lists its tags and digest. It holds no `openshift-install`: a run takes the one of the release it installs from your mirror, so a new OpenShift release needs no new image.

To build by hand instead, follow the steps below.

### 1. Prepare OCP binaries (internet-connected machine)

The `oc` and `helm` binaries are not committed to this repo. `scripts/fetch_binaries.sh 5.0.6` downloads them, each checked against its sha256, along with the terraform zip the Dockerfile copies. Or download them from your mirror registry and place them in `bin/` at the repo root before building:

```
bin/
  oc                        ← from OCP client tarball (linux/amd64)
  helm                      ← from get.helm.sh (linux/amd64)
```

### 2. Build the image

```bash
docker build --platform linux/amd64 -t ocp-bootstrap:4.20 .
```

`--platform linux/amd64` required on Apple Silicon / non-x86-64 build hosts —
otherwise image inherits host arch and dies at runtime with
`exec /usr/local/bin/python3: exec format error` on the amd64 vsphere target.

### 3. Transfer to airgap environment

```bash
# Save on internet-connected machine
docker save ocp-bootstrap:4.20 | gzip > ocp-bootstrap-4.20.tar.gz

# Copy tar to airgap bastion host, then load it there
docker load < ocp-bootstrap-4.20.tar.gz
```

### 4. Run in the airgap environment

Mount `config/` (cluster YAMLs + secrets) and `clusters/` (output artifacts) as volumes so they persist outside the container:

```bash
docker run --rm \
  -e VSPHERE_PASSWORD="your-vcenter-password" \
  -v $(pwd)/config:/app/config \
  -v $(pwd)/clusters:/app/clusters \
  ocp-bootstrap:4.20 --config config/clusters/<name>.yaml
```

All `bootstrap.py` flags work as normal:

```bash
# Generate configs only (no VMs)
docker run --rm -e VSPHERE_PASSWORD="..." \
  -v $(pwd)/config:/app/config -v $(pwd)/clusters:/app/clusters \
  ocp-bootstrap:4.20 --config config/clusters/<name>.yaml --skip-terraform

# Destroy a cluster
docker run --rm -e VSPHERE_PASSWORD="..." \
  -v $(pwd)/config:/app/config -v $(pwd)/clusters:/app/clusters \
  ocp-bootstrap:4.20 --config config/clusters/<name>.yaml --destroy
```

Place `config/pull-secret.json`, `config/ssh-public-key.pub`, and (if needed) `config/additional-trust-bundle.pem` on the bastion host before running — they are mounted in via the `config/` volume and are never baked into the image. See [docs/CONFIGURATION.md](docs/CONFIGURATION.md).

---

## After Bootstrap

```bash
export KUBECONFIG=clusters/my-cluster-01/auth/kubeconfig
oc get nodes
oc get clusteroperators
```

Once all nodes are `Ready` and all cluster operators are `Available`, proceed with Day2: install the OpenShift GitOps operator and point ArgoCD at your GitOps repository to manage infra labeling, LDAP, MCE, additional operators, and everything else.

If `argocd_hub_api_url` was set in the cluster config, the cluster is already registered in your hub ArgoCD — check Settings → Clusters in the ArgoCD UI.

## License

Copyright (c) 2026 the Authors listed in [LICENSE](LICENSE). All rights reserved.
This repository is visible for viewing only: copying, running, modifying or using it
in any way requires written permission from all of the Authors.
