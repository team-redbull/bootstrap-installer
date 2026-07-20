# ocp-bootstrap

Automated OpenShift UPI cluster provisioning on vSphere for disconnected (airgap) environments.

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
   .7    bootstrap               v4-internal-subnet.yaml
   .254  gateway)
     │
     ├──> openshift-install   (manifests → inject v4InternalSubnet → ignition)
     │
     ├──> Wildcard DNS API    (*.apps → all 3 infra IPs)
     │
     ├──> Terraform           (provision VMs + api/api-int DNS via exec provisioner)
     │
     ├──> CSR approval loop   (auto-approve until all nodes Ready)
     │
     └──> ArgoCD registration (optional — register spoke into hub ArgoCD)
```

**DNS topology — no VIPs, no load balancer required:**

| Record                       | Resolves to                                     |
| ----------------------------- | ----------------------------------------------- |
| `api.<cluster>.<domain>`     | All 3 control plane IPs (round-robin A records) |
| `api-int.<cluster>.<domain>` | All 3 control plane IPs (round-robin A records) |
| `*.apps.<cluster>.<domain>`  | All 3 infra node IPs (round-robin A records)    |

---

## Version Compatibility

Nothing in the image or the tool pins these — pick the row for the OCP
release you're installing, stage the matching binaries/template, and go.

| OCP version | `openshift-install-<ver>` / `oc` | `vm_template` (RHCOS OVA) | `terraform` binary | `vmware/vsphere` provider |
| --- | --- | --- | --- | --- |
| 4.19 | `openshift-install-4.19` | `rhcos-419` (import the matching RHCOS OVA into vCenter) | any ≥ 1.0 (`required_version >= 0.13` in `vsphere/versions.tf`) | ≥ 2.0 (repo mirrors 2.15.0, see `vsphere/providers/`) |
| 4.20 | `openshift-install-4.20` | `rhcos-420` | same | same |
| 4.21 | `openshift-install-4.21` | `rhcos-421` | same | same |

Rules of thumb:

- **`openshift-install` and `oc` must match the OCP minor version you're
  installing** — that's the one hard pin. Everything else is loose.
- **`vm_template`** (site/cluster config) must be the RHCOS OVA for that same
  minor — import it into vCenter first, name it to match.
- **`terraform` binary** — any recent 1.x works (`vsphere/versions.tf` only
  requires `>= 0.13`); it isn't tied to the OCP version at all.
- **Providers** (`vmware/vsphere`, `hashicorp/null`,
  `community-terraform-providers/ignition`) — versions in
  `vsphere/providers/` are whatever `terraform providers mirror` pulled last;
  re-run that command to bump them, independent of OCP version.

To add a new OCP version: drop `openshift-install-<ver>` + matching `oc` in
`bin/`, import the RHCOS OVA as `rhcos-<ver>`, set `vm_template`/
`openshift_install_bin` in the cluster or site config. No image rebuild.

---

## Quick Start (Docker — recommended)

The image is **version-agnostic**: it contains the Python tool only.
`terraform`, `oc`, `openshift-install`, and the Terraform provider mirror are
never baked in — you bind-mount them at `docker run`. Build the image once,
reuse it for every OCP release and Terraform version, forever. Full
walkthrough (including moving everything across an air gap):
[docs/BUILD_AND_AIRGAP.md](docs/BUILD_AND_AIRGAP.md).

There's also a no-Docker path if you'd rather run the tool directly on a
host — see [Alternative: run without Docker](#alternative-run-without-docker).

### 1. Build the image — **required**, one time

```bash
docker build --platform linux/amd64 -t bootstrap-installer:latest .
```

`--platform linux/amd64` is required on Apple Silicon / non-x86-64 build
hosts — otherwise the image inherits the host arch and dies at runtime with
`exec /usr/local/bin/python3: exec format error` on the amd64 vSphere target.

### 2. Stage binaries — **required**

None of `terraform`, `oc`, or `openshift-install` ship in the image. Put
them in a `bin/` directory next to `config/`:

```
bin/
  openshift-install-4.20    ← your mirror or mirror.openshift.com (linux/amd64)
  oc                        ← OCP client tarball (linux/amd64)
  terraform                 ← releases.hashicorp.com (linux/amd64)
```

And mirror the Terraform providers into `vsphere/providers/`:

```bash
cd vsphere/ && terraform providers mirror -platform=linux_amd64 providers/
```

(Only needed if you're actually running Terraform — skip this pair if
you're only ever going to run with `--skip-terraform`.)

### 3. Provide config and secrets — **required**

| Item | Required? | What |
| --- | --- | --- |
| `config/sites/<site>.yaml` | **required** | vCenter, vSphere topology, DNS — one per physical site |
| `config/clusters/<name>.yaml` | **required** | one per cluster — name, segment, port group |
| `config/pull-secret.json` | **required** | registry pull secret |
| `config/ssh-public-key.pub` | **required** | SSH key baked into ignition |
| `VSPHERE_PASSWORD` env var | **required** | vCenter password, never written to disk |
| `config/additional-trust-bundle.pem` | optional | only if your mirror/vCenter uses a self-signed cert |
| `argocd_hub_api_url` + token (cluster config) | optional | skip unless you want automatic ArgoCD hub registration |
| `compute_ip_offsets` (cluster/site config) | optional | empty by default — infra nodes handle all workloads |
| `vsphere_required_tag_category`/`_name` (defaults.yaml) | optional | pre-provisioning vSphere tag guard, leave empty to skip |

Full details: [Configuration](#configuration) below and
[docs/CONFIGURATION.md](docs/CONFIGURATION.md).

### 4. Run — **required**

```bash
export VSPHERE_PASSWORD="your-vcenter-password"

docker run --rm -it \
  -e VSPHERE_PASSWORD \
  -v "$(pwd)/config:/app/config" \
  -v "$(pwd)/clusters:/app/clusters" \
  -v "$(pwd)/bin:/opt/ocp-bin:ro" \
  -v "$(pwd)/vsphere/providers:/app/vsphere/providers:ro" \
  bootstrap-installer:latest --config config/clusters/<name>.yaml
```

| Mount | Contents | Required? |
| --- | --- | --- |
| `config/` | cluster YAMLs, pull secret, ssh key, trust bundle | **required** |
| `clusters/` | generated artifacts (ignition, tfstate, kubeconfig) persist here | **required** |
| `bin/` | `terraform`, `oc`, `openshift-install-<version>` | **required** unless using `--skip-terraform --skip-ignition` |
| `vsphere/providers/` | Terraform provider mirror | **required** unless using `--skip-terraform` |

To switch OCP or Terraform version later: drop the new binary in `bin/` (and
re-run the provider mirror step if the Terraform major version changed),
point `openshift_install_bin`/`terraform_bin` at it if the filename changed,
and run the same container again — no rebuild, no new image tag.

### Running on a local machine (not air-gapped)

Same four steps above, same image — the only thing air-gap adds is
saving/transferring/loading the image tarball across the gap (steps 3–5 in
[docs/BUILD_AND_AIRGAP.md](docs/BUILD_AND_AIRGAP.md)). On a machine that
already has network access to vCenter/DNS API/mirror registry, skip that and
just `docker build` then `docker run` directly, back to back:

```bash
# one time
docker build --platform linux/amd64 -t bootstrap-installer:latest .
mkdir -p bin
# copy openshift-install-<ver>, oc, terraform into bin/ — see Version Compatibility above
cd vsphere/ && terraform providers mirror -platform=linux_amd64 providers/ && cd ..

# every run
export VSPHERE_PASSWORD="your-vcenter-password"
docker run --rm -it \
  -e VSPHERE_PASSWORD \
  -v "$(pwd)/config:/app/config" \
  -v "$(pwd)/clusters:/app/clusters" \
  -v "$(pwd)/bin:/opt/ocp-bin:ro" \
  -v "$(pwd)/vsphere/providers:/app/vsphere/providers:ro" \
  bootstrap-installer:latest --config config/clusters/<name>.yaml
```

`--platform linux/amd64` still applies on Apple Silicon/arm64 even locally —
the vSphere target is always x86-64.

---

## Configuration

The tool uses a **three-layer merge** — each layer overrides the one above it:

```
config/defaults.yaml                   ← global defaults (sizing, offsets, tool paths) — required, ships with sane example values
  └── config/sites/<site>.yaml         ← per-site (vcenter, vSphere topology, DNS servers) — required, one per site
        └── config/clusters/<name>.yaml  ← per-cluster (name, segment, port group) — required, one per cluster
```

### 1. Global defaults — `config/defaults.yaml` (required, edit before first use)

```yaml
# IP layout
gateway_offset: 254
infra_ip_offsets: [1, 2, 3]
control_plane_ip_offsets: [4, 5, 6]
bootstrap_ip_offset: 7
compute_ip_offsets: []         # optional — empty = no compute nodes; e.g. [8, 9, 10] to add 3

# VM sizing
control_plane_num_cpus: 8
control_plane_memory: 24576   # MB
infra_num_cpus: 8
infra_memory: 32768           # MB

# Mirror registry — required, one entry per source; override per site/cluster if needed
image_mirrors:
  - source: quay.io/openshift-release-dev/ocp-release
    mirror: mirror.registry.example.local:5000/openshift/release
  - source: quay.io/openshift-release-dev/ocp-v4.0-art-dev
    mirror: mirror.registry.example.local:5000/openshift/release
  - source: registry.redhat.io
    mirror: mirror.registry.example.local:5000

# APIs — required
wildcard_dns_api_url: http://dns-api.example.local:8080/api/wildcard
vlan_manager_url: http://vlan-manager.example.local:8000
```

### 2. Site profile — `config/sites/<site>.yaml` (required, one per site)

Contains only what differs per physical site — vSphere topology and local network. Everything else (mirrors, APIs, sizing) is inherited from `defaults.yaml`. See `config/sites/site-a.yaml` as a reference:

```yaml
site_name: site-a

# vSphere — required
vcenter: vcenter.site-a.example.local
vcenter_user: administrator@vsphere.local
vcenter_password_env: VSPHERE_PASSWORD   # reads $VSPHERE_PASSWORD at runtime
datacenter: DC-SiteA
vsphere_cluster: Cluster-Prod-01
vsphere_datastore_cluster: DSC-Prod-SiteA
vsphere_dvs_name: DVS-Prod-SiteA
vsphere_folder: /DC-SiteA/vm/OCP-Clusters
vm_template: rhcos-420

# DNS / network — required
base_domain: ocp.example.local
search_domain: example.local
dns_servers:
  - 10.100.0.10
  - 10.100.0.11

# Optional — only if this site uses different endpoints than the defaults
# image_mirrors: ...
# wildcard_dns_api_url: ...
# vlan_manager_url: ...
```

#### vSphere tag guard (optional)

`defaults.yaml` sets a safety check that runs before Terraform touches any VM:

```yaml
vsphere_required_tag_category: "is_nvm_Allowed"
vsphere_required_tag_name: "yes"
```

If set, bootstrap aborts (before Terraform runs, via a vCenter REST API
check) unless `vsphere_cluster` (the compute cluster named in the site
profile, e.g. `Cluster-Prod-01` above) carries that tag — guards against
provisioning onto a compute cluster that wasn't cleared for this automation.
**Leave both empty to skip the check.**

### 3. Cluster config — `config/clusters/<cluster>.yaml` (required, one per cluster)

See `config/clusters/example-cluster.yaml` for a full reference:

```yaml
cluster_name: my-cluster-01        # required
site: site-a                       # required

# Required — set segment+vlan_id directly, or omit both to auto-allocate via VLAN Manager
segment: 10.0.5.0/24
vlan_id: 105

# Required — vSphere port group for this cluster's VMs
vm_network: VLAN105-OCP

# Optional — compute nodes (workers — infra nodes handle all workloads by default)
# compute_ip_offsets: [8, 9, 10]   # 3 compute nodes at .8, .9, .10

# Optional — ArgoCD hub registration (see below)
# argocd_hub_api_url: https://api.hub-cluster.example.com:6443
# argocd_hub_token: <sa-token>

# Optional — override any key from defaults.yaml or the site profile
# openshift_install_bin: /opt/ocp-bin/openshift-install-4.21
```

### Sensitive files (never committed)

Place these in `config/` before running — see
[docs/CONFIGURATION.md](docs/CONFIGURATION.md) for the full picture (fixed
paths, what each file looks like, the one env var):

| File                                  | Required | Description                              |
| -------------------------------------- | -------- | ----------------------------------------- |
| `config/pull-secret.json`             | **yes**  | Red Hat / mirror registry pull secret     |
| `config/ssh-public-key.pub`           | **yes**  | SSH public key baked into ignition        |
| `config/additional-trust-bundle.pem`  | no       | CA certificate for your mirror registry   |

Set the vCenter password as an environment variable (name must match `vcenter_password_env` in the site profile) — the only input that isn't a file under `config/`:

```bash
export VSPHERE_PASSWORD="your-vcenter-password"
```

---

## Usage

All flags work the same whether run via Docker (append after the image name) or natively (`python3 bootstrap.py ...`):

```bash
# Full bootstrap — ignition + DNS + Terraform + CSR approval (+ ArgoCD if configured)
--config config/clusters/my-cluster-01.yaml

# Generate configs only, no Terraform (dry-run / review) — optional
--config config/clusters/my-cluster-01.yaml --skip-terraform

# Re-run Terraform only (ignition already exists) — optional
--config config/clusters/my-cluster-01.yaml --skip-ignition --skip-dns

# Use a custom output directory — optional
--config config/clusters/my-cluster-01.yaml --work-dir /tmp/ocp-dry-run

# Destroy a previously provisioned cluster
--config config/clusters/my-cluster-01.yaml --destroy

# Extend the CSR approval window to 60 minutes — optional
--config config/clusters/my-cluster-01.yaml --csr-timeout 60

# Skip ArgoCD registration even if configured in the cluster YAML — optional
--config config/clusters/my-cluster-01.yaml --skip-argocd
```

Run `--help` for the full reference.

---

## ArgoCD Hub Registration (optional)

When `argocd_hub_api_url` is set in the cluster config, the bootstrap tool automatically registers the newly provisioned spoke cluster into ArgoCD on the hub after the cluster is Available. No `argocd` CLI is required — this talks to the Kubernetes API directly.

**How it works:**

1. Creates an `argocd-manager` ServiceAccount in `kube-system` on the spoke cluster
2. Creates a static (non-expiring) SA token Secret tied to that ServiceAccount
3. Binds `argocd-manager` to the `cluster-admin` ClusterRole
4. Applies an ArgoCD cluster Secret to the hub cluster's ArgoCD namespace

The cluster Secret uses the `argocd.argoproj.io/secret-type: cluster` label — ArgoCD watches for these and automatically adds the cluster to its inventory (no project name needed; projects are separate from cluster registration).

**Cluster config fields (all optional — feature is off unless `argocd_hub_api_url` is set):**

```yaml
argocd_hub_api_url: https://api.hub-cluster.example.com:6443   # required to enable the feature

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

## Alternative: run without Docker

Not recommended for airgap (more moving parts to keep in sync manually), but works if you'd rather not use containers.

### 1. Clone and install Python dependencies — required

```bash
git clone <repo-url>
cd bootstrap-installer
pip install -r requirements.txt
```

| Package    | Version  | Purpose                        |
| ---------- | -------- | ------------------------------- |
| `PyYAML`   | ≥ 6.0    | Config file parsing            |
| `Jinja2`   | ≥ 3.1    | Template rendering             |
| `requests` | ≥ 2.31   | DNS API + VLAN Manager calls   |

### 2. Install binaries — required

Fetch `terraform`, `oc`, and `openshift-install` yourself and put them on `PATH`:

| Binary | Source |
| --- | --- |
| `terraform` | `https://releases.hashicorp.com/terraform/` (linux/amd64 zip) |
| `oc`, `openshift-install` | your Red Hat / mirror registry — see [docs/BUILD_AND_AIRGAP.md](docs/BUILD_AND_AIRGAP.md) |

```bash
unzip terraform_*_linux_amd64.zip -d /usr/local/bin/
chmod +x /usr/local/bin/terraform
```

No `argocd` CLI is needed anywhere — hub registration talks to the Kubernetes API directly (`ocp_bootstrap/argocd.py`).

### 3. Terraform providers — required (unless using `--skip-terraform`)

```bash
cd vsphere/ && terraform providers mirror -platform=linux_amd64 providers/
```

Not committed to the repo (gitignored) — mirror them locally so `terraform init` never hits the public registry.

### 4. Run

```bash
python3 bootstrap.py --config config/clusters/<name>.yaml
```

---

## Project Structure

```
bootstrap-installer/
├── bootstrap.py                      # Entrypoint
├── Dockerfile                        # Version-agnostic image (Python + app code only)
├── requirements.txt
├── bin/                               # terraform / oc / openshift-install — gitignored, bind-mounted at runtime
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
│   ├── installer.py                  # openshift-install wrapper
│   ├── terraform.py                  # Terraform init/plan/apply/destroy
│   ├── dns.py                        # Wildcard DNS API call
│   ├── csr.py                        # CSR approval loop
│   ├── argocd.py                     # ArgoCD hub cluster registration
│   └── utils.py                      # Logging, run_cmd, validate_prerequisites
├── templates/
│   ├── install-config.yaml.j2        # OpenShift install config
│   ├── terraform.tfvars.j2           # Terraform input variables
│   └── v4-internal-subnet.yaml.j2   # OVN v4InternalSubnet manifest
└── vsphere/                          # Terraform root module
    ├── main.tf                       # VMs, folder, resource pool, DNS modules
    ├── variables.tf
    ├── versions.tf
    ├── .terraform.lock.hcl           # Committed — pins provider versions
    ├── providers/                    # Terraform provider mirror — gitignored, bind-mounted at runtime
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
| --------------------- | --------------------------------------------- |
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

## After Bootstrap

```bash
export KUBECONFIG=clusters/my-cluster-01/auth/kubeconfig
oc get nodes
oc get clusteroperators
```

Once all nodes are `Ready` and all cluster operators are `Available`, proceed with Day2: install the OpenShift GitOps operator and point ArgoCD at your GitOps repository to manage infra labeling, LDAP, MCE, additional operators, and everything else.

If `argocd_hub_api_url` was set in the cluster config, the cluster is already registered in your hub ArgoCD — check Settings → Clusters in the ArgoCD UI.
