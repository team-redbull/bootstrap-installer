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

Registry auth JSON. For airgap, only your mirror registry entry is actually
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

When present, it's also used to verify TLS on the vSphere tag-guard REST
check (`ocp_bootstrap/vsphere_check.py`). Without it, the check verifies
against the system trust store by default. To skip verification entirely
(not recommended), set `vsphere_insecure_skip_verify: true` explicitly in
the site/cluster config — the tag guard never falls back to unverified TLS
silently.

Note: the vSphere Terraform provider itself (`vsphere/main.tf`) still sets
`allow_unverified_ssl = true` unconditionally — a separate, pre-existing gap
not addressed here.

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
  -v $(pwd)/bin:/opt/ocp-bin:ro \
  -v $(pwd)/vsphere/providers:/app/vsphere/providers:ro \
  bootstrap-installer:latest --config config/clusters/<name>.yaml
```

`config/` carries every file input; one env var carries the one secret that
can't live on disk. `bin/` and `vsphere/providers/` carry the version-specific
binaries (terraform/oc/openshift-install) and the Terraform provider mirror —
the image itself has no version baked in, see
[BUILD_AND_AIRGAP.md](BUILD_AND_AIRGAP.md).

## vSphere tag guard (optional)

Optional pre-provisioning check: aborts if the target compute cluster (
`vsphere_cluster` in the site profile) lacks a specific vSphere tag. Set in
`config/defaults.yaml` or per-site:

```yaml
vsphere_required_tag_category: "is_nvm_Allowed"
vsphere_required_tag_name: "yes"
```

Leave `vsphere_required_tag_name` empty to skip the check. Runs via the
vCenter REST tagging API (`ocp_bootstrap/vsphere_check.py`) — not
expressible in Terraform, since the `vmware/vsphere` provider has no data
source that exposes which tags are attached to a compute cluster.
