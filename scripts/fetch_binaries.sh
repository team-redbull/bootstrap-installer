#!/usr/bin/env bash
# Puts the binaries the Dockerfile COPYs, and this repo does not hold, in place:
#
#   bin/oc                               from the LAST version given (give the newest last)
#   bin/helm                             renders the Cilium chart (cilium/)
#   utils_bin/terraform_<v>_linux_amd64.zip  the version the Dockerfile names
#
# and one that is NOT for the image, only for its test (tests/in_image.py):
#
#   installers/openshift-install-<major.minor>  one per OpenShift version given
#
# Every download is checked against its published sha256 (mirror.openshift.com's
# sha256sum.txt, HashiCorp's SHA256SUMS); terraform's also against the Git LFS
# pointer committed in utils_bin/, so the image gets the same bytes as before, and
# helm's against the sha256 pinned below.
# linux/amd64 only, like the image.
#
# Usage (repo root): scripts/fetch_binaries.sh 4.20.51 [4.22.27 5.0.6 ...]
# The CI image workflow runs it with its OCP_VERSIONS.
set -euo pipefail

if [ "$#" -eq 0 ]; then
  echo "usage: $0 <ocp-version> [<ocp-version> ...]   e.g. $0 4.20.51" >&2
  exit 2
fi

OCP_MIRROR="https://mirror.openshift.com/pub/openshift-v4/x86_64/clients/ocp"
HASHICORP="https://releases.hashicorp.com/terraform"
HELM="helm-v3.19.0-linux-amd64.tar.gz"
HELM_SHA256="a7f81ce08007091b86d8bd696eb4d86b8d0f2e1b9f6c714be62f82f96a594496"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

fetch() { curl -fsSL --retry 3 --retry-delay 5 -o "$2" "$1"; }

# check <sums file> <file name>: the file in $work matches its line in the sums file.
check() {
  local line
  line="$(grep -E "^[0-9a-f]{64}  $2\$" "$work/$1")" || {
    echo "$2 is not listed in $1" >&2
    exit 1
  }
  (cd "$work" && printf '%s\n' "$line" | sha256sum --check --quiet -)
}

mkdir -p bin installers utils_bin

for version in "$@"; do
  if ! [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "not an OpenShift release version (x.y.z): $version" >&2
    exit 2
  fi
  minor="${version%.*}"
  echo "openshift-install and oc ${version}"
  fetch "$OCP_MIRROR/$version/sha256sum.txt" "$work/sha256sum.txt"
  for tarball in openshift-install-linux.tar.gz openshift-client-linux.tar.gz; do
    fetch "$OCP_MIRROR/$version/$tarball" "$work/$tarball"
    check sha256sum.txt "$tarball"
  done
  tar -xzf "$work/openshift-install-linux.tar.gz" -C "$work" openshift-install
  mv "$work/openshift-install" "installers/openshift-install-$minor"
  tar -xzf "$work/openshift-client-linux.tar.gz" -C "$work" oc
  mv "$work/oc" bin/oc
  rm -f "$work"/*.tar.gz
done

echo "${HELM%.tar.gz}"
fetch "https://get.helm.sh/$HELM" "$work/$HELM"
printf '%s  %s\n' "$HELM_SHA256" "$work/$HELM" | sha256sum --check --quiet -
tar -xzf "$work/$HELM" -C "$work" linux-amd64/helm
mv "$work/linux-amd64/helm" bin/helm

# Terraform: the version is the one the Dockerfile COPYs, so the two cannot disagree.
zip="$(grep -oE 'terraform_[0-9]+\.[0-9]+\.[0-9]+_linux_amd64\.zip' Dockerfile | head -n1)"
if [ -z "$zip" ]; then
  echo "the Dockerfile names no terraform_<version>_linux_amd64.zip" >&2
  exit 1
fi
tf_version="${zip#terraform_}"
tf_version="${tf_version%_linux_amd64.zip}"
echo "terraform ${tf_version}"
pointer_oid=""
if [ -f "utils_bin/$zip" ] && [ "$(head -n1 "utils_bin/$zip")" = "version https://git-lfs.github.com/spec/v1" ]; then
  pointer_oid="$(sed -n 's/^oid sha256://p' "utils_bin/$zip")"
fi
fetch "$HASHICORP/$tf_version/terraform_${tf_version}_SHA256SUMS" "$work/SHA256SUMS"
fetch "$HASHICORP/$tf_version/$zip" "$work/$zip"
check SHA256SUMS "$zip"
if [ -n "$pointer_oid" ]; then
  got="$(sha256sum "$work/$zip" | cut -d' ' -f1)"
  if [ "$got" != "$pointer_oid" ]; then
    echo "$zip from HashiCorp ($got) is not the one committed in utils_bin/ ($pointer_oid)" >&2
    exit 1
  fi
fi
mv "$work/$zip" "utils_bin/$zip"

chmod +x bin/* installers/*
ls -l bin installers "utils_bin/$zip"
