import logging
import re
import sys
from typing import Any, Dict, List

from .constants import PULL_SECRET_FILE, SSH_PUBLIC_KEY_FILE, TRUST_BUNDLE_FILE
from .vsphere_check import VSphereTagCheckError, check_required_tag

_HOST = r"[A-Za-z0-9.:-]+"


def setting_problems(profile: Dict[str, Any]) -> List[str]:
    """What shows only once the VMs run (ntp_servers, node_mtu), or reaches a shell (dns_update_server)."""
    problems = []
    dns_server = profile.get("dns_update_server") or ""
    if dns_server and not re.fullmatch(_HOST, str(dns_server)):
        problems.append(f"dns_update_server must be one host name or address, not {dns_server!r}")
    servers = profile.get("ntp_servers") or []
    if not isinstance(servers, list) or not all(isinstance(s, str) and re.fullmatch(_HOST, s) for s in servers):
        problems.append(f"ntp_servers must be a list of host names or addresses, not {servers!r}")
    mtu = profile.get("node_mtu", 9000)
    if type(mtu) is not int or not 1400 <= mtu <= 9000:
        problems.append(f"node_mtu must be a number from 1400 to 9000, not {mtu!r}")
    return problems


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
    missing += setting_problems(profile)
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
