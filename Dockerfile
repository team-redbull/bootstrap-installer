FROM python:3.11-slim

WORKDIR /app

# Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# App code only. No terraform / oc / openshift-install / providers baked in —
# this image is intentionally version-agnostic. Those binaries are bind-mounted
# at `docker run` from a host directory (see docs/BUILD_AND_AIRGAP.md), so the
# same image works for any OCP release or Terraform version, forever — no
# rebuild when a new version comes out.
COPY . .

# Mount point for the host bin dir (terraform, oc, openshift-install-<version>).
# `docker run -v $(pwd)/bin:/opt/ocp-bin:ro ...`
ENV PATH="/opt/ocp-bin:${PATH}"

ENTRYPOINT ["python3", "bootstrap.py"]
