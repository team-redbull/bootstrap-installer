# Configuration

Single place to see everything the container needs, and where it lives. Two
kinds of input:

- **Files** — always under the mounted `config/` volume, fixed names.
- **Env vars** — exactly one: `VSPHERE_PASSWORD`. Nothing else is read from
  the environment. If it's a secret and it's not the vCenter password, it's a
  file under `config/`, not an env var.

Everything is checked up front, before any provisioning starts (binaries by
`validate_prerequisites()`, these inputs by `validate_inputs()` in
`ocp_bootstrap/validate_inputs.py`) — a missing file or a vSphere cluster
without the required tag fails immediately, not partway through a run.

## Layout

```
config/
├── defaults.yaml                  # global defaults (git-tracked)
├── sites/<site>.yaml               # per-site overrides (git-tracked)
├── clusters/<name>.yaml            # per-cluster overrides (git-tracked)
├── pull-secret.json                # required, gitignored
├── ssh-public-key.pub              # required, gitignored
└── additional-trust-bundle.pem     # optional, gitignored
```

These three files are read from exactly these paths — not configurable, no
site-profile override, no environment-variable fallback. See
`ocp_bootstrap/constants.py` (`PULL_SECRET_FILE`, `SSH_PUBLIC_KEY_FILE`,
`TRUST_BUNDLE_FILE`) for the source of truth.

### `config/pull-secret.json` (required)

Registry auth JSON. A run also takes `openshift-install` from your mirror with it. For airgap, only your mirror registry entry is actually
used at install time — others (`cloud.openshift.com`, `quay.io`, etc.) are
harmless if present but not required.

```json
{
  "auths": {
    "your-mirror-registry.local:5000": {
      "auth": "dXNlcjpwYXNz"
    }
  }
}
```

`auth` is base64 of `user:pass`: `echo -n 'user:pass' | base64`.

### `config/ssh-public-key.pub` (required)

Plain OpenSSH public key, one line, gets baked into ignition for node access:

```
ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI... you@example.com
```

### `config/additional-trust-bundle.pem` (optional)

Only needed if your mirror registry (or vCenter) presents a self-signed or
internal-CA certificate. Plain PEM:

```
-----BEGIN CERTIFICATE-----
MIID...
-----END CERTIFICATE-----
```

When present, it's also used to verify vCenter's TLS, for the vSphere tag guard
(`ocp_bootstrap/vsphere_check.py`) and the port group search, and then it alone: it must
hold vCenter's CA too. Without it, they verify against the system trust store.

**With a self-signed vCenter, a site that uses the tag guard, or gives only the end of a
[port group's name](#the-port-group), must do one of two things:**
put that vCenter's CA in this file, or set `vsphere_insecure_skip_verify: true` in the
site profile. The guard never falls back to unverified TLS silently.

Note: the vSphere Terraform provider itself (`vsphere/main.tf`) still sets
`allow_unverified_ssl = true` unconditionally — a separate, pre-existing gap
not addressed here.

## OpenShift version and network plugin

`openshift_version`, `vm_templates`, `cni`, `cilium_image_registry` and `cilium_values`:
see [VERSIONS_AND_CNI.md](VERSIONS_AND_CNI.md).

## The one env var

```bash
export VSPHERE_PASSWORD="..."
```

Name is configurable per site via `vcenter_password_env` in
`config/sites/<site>.yaml` (defaults to `VSPHERE_PASSWORD`), but the value
itself must come from the environment — never written to a file, never
baked into the image.

## Docker

```bash
docker run --rm \
  -e VSPHERE_PASSWORD="your-vcenter-password" \
  -v $(pwd)/config:/app/config \
  -v $(pwd)/clusters:/app/clusters \
  ocp-bootstrap:4.20 --config config/clusters/<name>.yaml
```

One volume (`config/`) carries every file input; one env var carries the one
secret that can't live on disk. Nothing else to wire up.

## Which DNS server gets the records

The run adds its records (`api`, `api-int`, an A and a PTR record per node) with `nsupdate`. By
default `nsupdate` asks the container's resolver which server has the zone, and sends the update
there. **Inside a Kubernetes cluster that goes wrong for the PTR records:** the cluster's CoreDNS
answers for every `in-addr.arpa` zone itself, so it gets the update, and refuses it (`NOTIMP`).
Name the server in the site profile, and the records go there wherever the container runs:

```yaml
dns_update_server: 10.100.0.10     # one name or address: a server that takes dynamic updates
```

## The port group

`vm_network` is the port group's name, or **the end of it**: Cisco ACI names a port group by its path,
`tenant|application|EPG`, and the EPG alone is enough. The run asks vCenter for the port groups of the
site's switch (`vsphere_dvs_name`) and takes the one with that name, else the one whose path ends in it. It
logs the name it took. None, or more than one, stops the run before it creates anything, with the names it
found. Port groups of another switch do not count, because terraform does not look there either.

If vCenter cannot be asked (a certificate that is not trusted), the run warns, and terraform looks for exactly the name given. A self-signed vCenter needs its
CA in `additional-trust-bundle.pem`, or `vsphere_insecure_skip_verify: true`.

## What terraform may replace

The run reads terraform's saved plan before it applies it. A plan that deletes or replaces a VM, a folder or
a resource pool stops there, with what it would delete and why, and nothing is applied. It happens when a
VM's creation failed half way (terraform calls it tainted), or when a setting changed that a VM cannot take
in place. DNS records are the exception: one that was refused is sent again.

To replace it on purpose, read the plan in the log and run it again with
`--skip-ignition --allow-replace`.

## vSphere tag guard

Optional pre-provisioning check, off by default: aborts if the target compute cluster (
`vsphere_cluster` in the site profile) lacks a specific vSphere tag. Set both per site:

```yaml
vsphere_required_tag_category: "automation"
vsphere_required_tag_name: "allowed"
```

Runs via the
vCenter REST tagging API (`ocp_bootstrap/vsphere_check.py`) — not
expressible in Terraform, since the `vmware/vsphere` provider has no data
source that exposes which tags are attached to a compute cluster.
