# Build the image and get it into an air-gapped environment

Two machines involved:

- **Build host** — has internet access, used to assemble the image.
- **Air-gapped host** — no internet, runs the image against the disconnected vSphere env.

## 1. Stage binaries on the build host

The Dockerfile bakes in everything the tool needs so the air-gapped host
never fetches anything at runtime.

`scripts/fetch_binaries.sh <version>...` does this whole step (e.g.
`scripts/fetch_binaries.sh 4.20.51 4.22.27 5.0.6`, oldest first), checking every
download against its published sha256. CI runs it too: `.github/workflows/image.yml` publishes
`ghcr.io/team-redbull/bootstrap-installer` on every push to `main`. By hand:

```bash
mkdir -p bin
```

Drop into `bin/`:

| File | Source |
|---|---|
| `openshift-install-<version>` | mirror or `https://mirror.openshift.com/pub/openshift-v4/clients/ocp/<version>/` — download `openshift-install-linux.tar.gz`, extract, rename binary to `openshift-install-<version>` |
| `oc` | same page, `openshift-client-linux.tar.gz`, of the newest version |
| `helm` | `https://get.helm.sh/helm-v3.19.0-linux-amd64.tar.gz` (renders Cilium) |

You can drop more than one `openshift-install-<version>` in `bin/` (e.g.
`openshift-install-4.22`, `openshift-install-5.0`) — all get copied into the
image. Switching versions later is a config change
(`openshift_version` in `config/sites/<site>.yaml` or
`config/clusters/<cluster>.yaml`), no rebuild.

`terraform` is already vendored in `utils_bin/` (Git LFS, `git lfs pull`) —
nothing to fetch for it. No `argocd` CLI: ArgoCD hub registration runs through `oc`.

## 2. Build the image

```bash
docker build --platform linux/amd64 -t bootstrap-installer:<tag> .
```

Use a tag that means something to you (date, OCP version, git sha) — the
image has no version baked into its name.

**`--platform linux/amd64` is required if building on Apple Silicon (arm64)
or any non-x86-64 host.** Target vSphere hosts are x86-64; without this flag
Docker builds for the host's native arch and the container fails at runtime
with `exec /usr/local/bin/python3: exec format error`. All vendored binaries
(`bin/oc`, `bin/openshift-install-*`, `utils_bin/terraform`)
are already amd64 — only the base Python image arch was wrong.

## 3. Export the image

```bash
docker save bootstrap-installer:<tag> | gzip > bootstrap-installer-<tag>.tar.gz
```

## 4. Move it across the air gap

Copy `bootstrap-installer-<tag>.tar.gz` across on whatever media your
environment allows (USB, approved transfer host, etc.). Nothing else from
the build host is required — `config/` and `clusters/` for a specific
cluster run are edited/mounted on the air-gapped host itself.

## 5. Load it on the air-gapped host

```bash
gunzip -c bootstrap-installer-<tag>.tar.gz | docker load
```

If the air-gapped host pulls images from an internal registry instead of
running `docker load` directly:

```bash
docker load < bootstrap-installer-<tag>.tar.gz
docker tag bootstrap-installer:<tag> internal-registry.local:5000/bootstrap-installer:<tag>
docker push internal-registry.local:5000/bootstrap-installer:<tag>
```

## 6. Run it

```bash
export VSPHERE_PASSWORD="..."
docker run --rm -it \
  -e VSPHERE_PASSWORD \
  -v "$(pwd)/config:/app/config" \
  -v "$(pwd)/clusters:/app/clusters" \
  bootstrap-installer:<tag> --config config/clusters/<name>.yaml
```

Mount `config/` and `clusters/` so cluster definitions, secrets
(`config/pull-secret.json`, `config/ssh-public-key.pub`,
`config/additional-trust-bundle.pem` — see
[CONFIGURATION.md](CONFIGURATION.md)) and generated artifacts (ignition,
tfstate, kubeconfig) persist outside the container.

## Notes

- This only covers getting the **tool's** image across the air gap. Mirroring
  the actual OCP release payload into your internal registry
  (`image_mirrors` in `config/defaults.yaml`) is a separate step, done with
  your existing `oc-mirror`/registry process before first install
  ([VERSIONS_AND_CNI.md](VERSIONS_AND_CNI.md): what each version and Cilium need there).
- `vsphere/providers/` (Terraform provider binaries) is already committed —
  no registry access needed for `terraform init`.
