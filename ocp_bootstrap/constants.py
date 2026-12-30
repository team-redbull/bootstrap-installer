from pathlib import Path

# Project root = one level above this package directory
SCRIPT_DIR = Path(__file__).parent.parent.resolve()

TEMPLATES_DIR = SCRIPT_DIR / "templates"
CONFIG_DIR = SCRIPT_DIR / "config"
SITES_DIR = CONFIG_DIR / "sites"
CLUSTERS_DIR = CONFIG_DIR / "clusters"
DEFAULTS_FILE = CONFIG_DIR / "defaults.yaml"
DEFAULT_WORK_DIR = SCRIPT_DIR / "clusters"
TERRAFORM_DIR = SCRIPT_DIR / "vsphere"
ARGOCD_ACCOUNT_FILE = TEMPLATES_DIR / "argocd-serviceaccount.yaml"
CILIUM_CHART = SCRIPT_DIR / "cilium" / "cilium-1.20.6.tgz"

# Secrets/certs the container needs — always under config/ (the one mounted
# volume), fixed filenames, no env-var fallback. See docs/CONFIGURATION.md.
PULL_SECRET_FILE = CONFIG_DIR / "pull-secret.json"
SSH_PUBLIC_KEY_FILE = CONFIG_DIR / "ssh-public-key.pub"
TRUST_BUNDLE_FILE = CONFIG_DIR / "additional-trust-bundle.pem"
