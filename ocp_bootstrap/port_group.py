"""The vSphere port group of the cluster's VMs, found by the end of its name.

Cisco ACI names a port group by its path, tenant|application|EPG, and the path differs between
sites and inside one. The segment knows only the EPG. So vm_network may be just that: vCenter is
asked for the port groups of the datacenter, and the one that ends in it is taken.
"""
import logging
import re
from typing import Any, Dict, Iterable, List
from urllib.parse import unquote, urlencode

import requests

from .vsphere_check import VSphereTagCheckError, datacenter_id, get, login, tls_verify

# What ACI can put between the parts of the path. A name that only ends alike is another network.
_SEPARATORS = "|/~!^+="


class PortGroupError(RuntimeError):
    """vm_network does not say which port group."""


def matching(wanted: str, names: Iterable[str]) -> List[str]:
    """The port groups `wanted` can mean: the one with exactly that name, else those that end in it."""
    found = set(names)
    if wanted in found:
        return [wanted]
    end = re.compile(f"[{re.escape(_SEPARATORS)}]{re.escape(wanted)}$")
    return sorted(name for name in found if end.search(unquote(name)))  # vCenter writes a / as %2f


def find_port_group(profile: Dict[str, Any], logger: logging.Logger) -> str:
    """The whole name of the port group vm_network means. Raises PortGroupError for none, or for several."""
    wanted, server, datacenter = profile["vm_network"], profile["vcenter"], profile["datacenter"]
    try:
        verify = tls_verify(profile, logger)
        session = login(server, profile["vcenter_user"], profile.get("vcenter_password", ""), verify)
        query = urlencode({"filter.types": "DISTRIBUTED_PORTGROUP",
                           "filter.datacenters": datacenter_id(server, session, datacenter, verify)})
        names = [network["name"] for network in get(server, session, f"/rest/vcenter/network?{query}", verify)]
    except (requests.RequestException, VSphereTagCheckError) as e:
        logger.warning(f"Port group: vCenter {server} did not list its networks, so terraform looks for exactly "
                       f"{wanted!r}. With a certificate that is not trusted, set vsphere_insecure_skip_verify: true; "
                       f"a datacenter with over 1000 port groups needs the whole name in vm_network. {e}")
        return wanted
    found = matching(wanted, names)
    if len(found) > 1:
        raise PortGroupError(f"{len(found)} port groups in {datacenter} end in {wanted!r}: {', '.join(found)}. "
                             "Set vm_network to the whole name of one")
    if not found and "/" in wanted:  # an inventory path, which terraform takes and vCenter's list does not show
        return wanted
    if not found:
        raise PortGroupError(f"none of the {len(names)} port groups in {datacenter} is {wanted!r} or ends in it. "
                             "Is it in this vCenter, and may this user see it?")
    logger.info(f"Port group: {found[0]}" + ("" if found[0] == wanted else f" (found by {wanted})"))
    return found[0]
