# Build the image and run it air-gapped

## The core idea

The image is **version-agnostic**: it carries the Python tool and nothing
else. `terraform`, `oc`, `openshift-install`, and the Terraform provider
mirror are never baked in — you bind-mount them from a host directory at
`docker run`. That means:

- **One image, any version.** Building the image once is a one-time step.
  A new OCP release or Terraform version is a file drop on the host, not a
  rebuild.
- **No version tag on the image.** `bootstrap-installer:latest` (or any tag
  you like) is all you ever need.

Two machines involved:

- **Build host** — has internet access, used to build the image and stage
  binaries.
- **Air-gapped host** — no internet, runs the container against the
  disconnected vSphere environment.

---

## 1. Build the image (build host) — required, one time

```bash
docker build --platform linux/amd64 -t bootstrap-installer:latest .
```

**`--platform linux/amd64` is required if building on Apple Silicon (arm64)
or any non-x86-64 host.** Target vSphere hosts are x86-64; without this flag
Docker builds for the host's native arch and the container fails at runtime
with `exec /usr/local/bin/python3: exec format error`.

The image only contains the Python app + dependencies — no OCP version, no
Terraform version, nothing to keep in sync as those change.

## 2. Stage the binaries the container will mount (build host) — required

Two host directories, kept **outside** the image. Both are required for a
full run; skip the ones tied to a phase you're always going to `--skip-*`.

### `bin/` — terraform / oc / openshift-install (required, unless `--skip-terraform --skip-ignition`)

```bash
mkdir -p bin
```

| File | Source |
|---|---|
| `openshift-install-<version>` | mirror or `https://mirror.openshift.com/pub/openshift-v4/clients/ocp/<version>/` — download `openshift-install-linux.tar.gz`, extract, rename binary to `openshift-install-<version>` |
| `oc` | same page, `openshift-client-linux.tar.gz` |
| `terraform` | `https://releases.hashicorp.com/terraform/` — download the linux/amd64 zip, extract `terraform` |

You can drop more than one `openshift-install-<version>` in `bin/` (e.g.
`openshift-install-4.20`, `openshift-install-4.21`) if you run multiple
clusters at different versions concurrently — the config picks which one via
`openshift_install_bin` (`config/sites/<site>.yaml` or
`config/clusters/<cluster>.yaml`, see `config/defaults.yaml`). Same idea
applies to `terraform` if you ever need two Terraform versions side by side
— name them `terraform-1.14.6` etc. and point `terraform_bin` at the right
one.

All of `bin/` gets mounted read-only onto `/opt/ocp-bin` (on `PATH` in the
container) at run time — nothing here needs to be baked into the image.

### `vsphere/providers/` — Terraform provider mirror (required, unless `--skip-terraform`)

```bash
cd vsphere/
terraform providers mirror -platform=linux_amd64 providers/
```

This is version-adjacent to whichever `terraform` binary you staged above —
re-run it if you change Terraform major versions or add/update a provider.
Not committed to the repo (gitignored); it travels across the air gap as a
plain directory alongside `bin/`.

## 3. Export the image (build host) — required

```bash
docker save bootstrap-installer:latest | gzip > bootstrap-installer.tar.gz
```

## 4. Move everything across the air gap — required

Three things travel across, all as plain files/directories (USB, approved
transfer host, etc.):

1. `bootstrap-installer.tar.gz` — the image (built once, reused forever)
2. `bin/` — terraform / oc / openshift-install binaries
3. `vsphere/providers/` — the Terraform provider mirror

`config/` and `clusters/` for a specific cluster run are edited directly on
the air-gapped host — they don't need to come from the build host.

## 5. Load the image on the air-gapped host — required

```bash
gunzip -c bootstrap-installer.tar.gz | docker load
```

If the air-gapped host pulls images from an internal registry instead of
running `docker load` directly:

```bash
docker load < bootstrap-installer.tar.gz
docker tag bootstrap-installer:latest internal-registry.local:5000/bootstrap-installer:latest
docker push internal-registry.local:5000/bootstrap-installer:latest
```

## 6. Run it

```bash
export VSPHERE_PASSWORD="..."
docker run --rm -it \
  -e VSPHERE_PASSWORD \
  -v "$(pwd)/config:/app/config" \
  -v "$(pwd)/clusters:/app/clusters" \
  -v "$(pwd)/bin:/opt/ocp-bin:ro" \
  -v "$(pwd)/vsphere/providers:/app/vsphere/providers:ro" \
  bootstrap-installer:latest --config config/clusters/<name>.yaml
```

| Mount | Contents |
|---|---|
| `config/` | cluster YAMLs, pull secret, ssh key, trust bundle — see [CONFIGURATION.md](CONFIGURATION.md) |
| `clusters/` | generated artifacts (ignition, tfstate, kubeconfig) persist here |
| `bin/` | `terraform`, `oc`, `openshift-install-<version>` — read-only, on `PATH` in the container |
| `vsphere/providers/` | Terraform provider mirror — read-only |

To switch OCP or Terraform version for the next run: drop the new binary in
`bin/` (and re-run the provider mirror step if the Terraform major version
changed), update `openshift_install_bin`/`terraform_bin` in config if needed,
and run the same container again — no rebuild, no new image tag.

## Notes

- This only covers getting the **tool's** image and its runtime dependencies
  across the air gap. Mirroring the actual OCP release payload into your
  internal registry (`image_mirrors` in `config/defaults.yaml`) is a separate
  step, done with your existing `oc-mirror`/registry process before first
  install.
- The ArgoCD hub registration step talks to the Kubernetes API directly
  (`ocp_bootstrap/argocd.py`) — no `argocd` CLI binary is needed anywhere in
  this flow.
