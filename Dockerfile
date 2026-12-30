FROM python:3.11-slim

# bind9-dnsutils: nsupdate, which terraform's DNS modules run.
RUN apt-get update && apt-get install -y --no-install-recommends \
    bind9-dnsutils \
    unzip \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Terraform (linux/amd64; Git LFS in utils_bin/ — `git lfs pull`, or
# scripts/fetch_binaries.sh, which downloads the same file and checks it)
COPY utils_bin/terraform_1.14.6_linux_amd64.zip /tmp/
RUN unzip /tmp/terraform_1.14.6_linux_amd64.zip -d /usr/local/bin/ \
    && chmod +x /usr/local/bin/terraform \
    && rm /tmp/terraform_1.14.6_linux_amd64.zip

# No argocd CLI: ArgoCD hub registration (ocp_bootstrap/argocd.py) runs through `oc`.

# bin/oc and bin/helm (renders Cilium): scripts/fetch_binaries.sh <version> puts them there.
# No openshift-install: a run takes the one of the release it installs from the site's
# mirror, with this oc (ocp_bootstrap/installer.py). So any mirrored release installs
# with the same image, and the image is 1.3 GB smaller.
#
# Dedicated dir (not /usr/local/bin) so nothing in bin/ can collide with or
# overwrite base-image binaries (python3, sh, etc). Found through PATH.
# --chmod, not a RUN: that would store every binary a second time.
COPY --chmod=755 bin/ /opt/ocp-bin/
ENV PATH="/opt/ocp-bin:${PATH}"

# App. By name: `COPY . .` would add bin/ and utils_bin/ again.
COPY bootstrap.py ./
COPY ocp_bootstrap/ ocp_bootstrap/
COPY templates/ templates/
COPY cilium/ cilium/
COPY config/ config/
COPY vsphere/ vsphere/
RUN mkdir clusters

ENTRYPOINT ["python3", "bootstrap.py"]
