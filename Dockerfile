FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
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

# OCP binaries — download from your mirror and place in bin/ before building
# (scripts/fetch_binaries.sh <version>... does it from mirror.openshift.com).
# Drop one openshift-install-<version> per OCP version you need (e.g.
# bin/openshift-install-4.20, bin/openshift-install-4.21) plus bin/oc.
# All get baked into the image; switching versions is just a config change
# (openshift_install_bin in the site/cluster yaml) — no Dockerfile edit needed.
#
# Dedicated dir (not /usr/local/bin) so nothing in bin/ can collide with or
# overwrite base-image binaries (python3, sh, etc). Callable bare via PATH,
# matching the absolute paths hardcoded in config/defaults.yaml
# (terraform_bin, openshift_install_bin — update those if you change this dir).
COPY bin/ /opt/ocp-bin/
RUN chmod +x /opt/ocp-bin/*
ENV PATH="/opt/ocp-bin:${PATH}"

# App
COPY . .

ENTRYPOINT ["python3", "bootstrap.py"]
