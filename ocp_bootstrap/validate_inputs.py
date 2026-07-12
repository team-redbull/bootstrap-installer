import logging
import sys
from typing import Any, Dict

from .constants import PULL_SECRET_FILE, SSH_PUBLIC_KEY_FILE, TRUST_BUNDLE_FILE
from .vsphere_check import VSphereTagCheckError, check_required_tag


def validate_inputs(profile: Dict[str, Any], logger: logging.Logger) -> None:
    """Fail fast on missing/invalid inputs, before any provisioning starts.

    Covers what validate_prerequisites() (binaries) doesn't: the files and
    live vCenter state every run actually needs. See docs/CONFIGURATION.md
    for where each of these is expected to live.
    """
    missing = []
    if not PULL_SECRET_FILE.exists():
        missing.append(f"Pull secret not found: {PULL_SECRET_FILE}")
    if not SSH_PUBLIC_KEY_FILE.exists():
        missing.append(f"SSH public key not found: {SSH_PUBLIC_KEY_FILE}")
    if missing:
        for m in missing:
            logger.error(m)
        logger.error("See docs/CONFIGURATION.md for what to place under config/")
        sys.exit(1)

    if TRUST_BUNDLE_FILE.exists():
        logger.info(f"Using additional trust bundle: {TRUST_BUNDLE_FILE}")

    try:
        check_required_tag(profile, logger)
    except VSphereTagCheckError as e:
        logger.error(str(e))
        sys.exit(1)
