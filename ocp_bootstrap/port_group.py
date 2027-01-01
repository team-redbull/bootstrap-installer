"""The vSphere port group of the cluster's VMs, found by the end of its name.

Cisco ACI names a port group by its path, tenant|application|EPG, and the path differs between
sites and inside one. The segment knows only the EPG. So vm_network may be just that: vCenter is
asked for the port groups of the site's switch (vsphere_dvs_name), and the one that ends in it is
taken. Of that switch only, because vsphere/main.tf looks nowhere else: another switch of the
datacenter may have a port group of the same EPG, or of exactly that name.

Over pyVmomi: vCenter's REST API does not say which switch a port group is on.
"""
import logging
import re
import ssl
from http.client import HTTPException
from typing import Any, Dict, Iterable, List
from urllib.parse import unquote

from pyVim.connect import Disconnect, SmartConnect
from pyVmomi import vim, vmodl

from .vsphere_check import REST_TIMEOUT, tls_verify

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


def _below(content: Any, root: Any, kind: Any, *properties: str) -> List[Dict[str, Any]]:
    """Every object of this kind below root: its properties, and itself as `object`."""
    view = content.viewManager.CreateContainerView(root, [kind], True)
    collector = vmodl.query.PropertyCollector
    spec = collector.FilterSpec(
        objectSet=[collector.ObjectSpec(obj=view, skip=True, selectSet=[
            collector.TraversalSpec(type=vim.view.ContainerView, path="view", skip=False)])],
        propSet=[collector.PropertySpec(type=kind, pathSet=list(properties))])
    return [{"object": found.obj, **{p.name: p.val for p in found.propSet}}
            for found in content.propertyCollector.RetrieveContents([spec])]


def _named(content: Any, root: Any, kind: Any, path: str) -> List[Any]:
    """The objects of that name. terraform takes an inventory path too: its last part is the name."""
    name = path.rstrip("/").rpartition("/")[2]
    found = [o["object"] for o in _below(content, root, kind, "name") if unquote(o["name"]) == unquote(name)]
    if not found:
        raise LookupError(f"vCenter shows this user no {kind.__name__.rpartition('.')[2]} named {name!r}")
    return found


def switch_port_groups(profile: Dict[str, Any], logger: logging.Logger) -> List[str]:
    """The names of the port groups on the site's switch."""
    verify = tls_verify(profile, logger)
    context = ssl.create_default_context(cafile=verify if isinstance(verify, str) else None)
    if verify is False:
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    host, _, port = profile["vcenter"].partition(":")
    service = SmartConnect(host=host, port=int(port or 443), user=profile["vcenter_user"],
                           pwd=profile.get("vcenter_password", ""), sslContext=context, httpConnectionTimeout=REST_TIMEOUT)
    try:
        content = service.RetrieveContent()
        datacenter = _named(content, content.rootFolder, vim.Datacenter, profile["datacenter"])[0]
        switches = _named(content, datacenter, vim.DistributedVirtualSwitch, profile["vsphere_dvs_name"])
        return [group["name"] for group in _below(content, datacenter, vim.dvs.DistributedVirtualPortgroup,
                                                  "name", "config.distributedVirtualSwitch")
                if group.get("config.distributedVirtualSwitch") in switches]
    finally:
        Disconnect(service)


def find_port_group(profile: Dict[str, Any], logger: logging.Logger) -> str:
    """The whole name of the port group vm_network means. Raises PortGroupError for none, or for several."""
    wanted, switch = profile["vm_network"], profile.get("vsphere_dvs_name")
    if not switch:
        return wanted  # build_template_context says so
    try:
        names = switch_port_groups(profile, logger)
    except (vmodl.MethodFault, OSError, HTTPException, LookupError) as e:
        logger.warning(f"Port group: vCenter {profile['vcenter']} did not list the port groups of {switch}, so terraform "
                       f"looks for exactly {wanted!r}. With a certificate that is not trusted, set "
                       f"vsphere_insecure_skip_verify: true. {getattr(e, 'msg', None) or e}")
        return wanted
    found = matching(wanted, names)
    if len(found) > 1:
        raise PortGroupError(f"{len(found)} port groups on {switch} end in {wanted!r}: {', '.join(found)}. "
                             "Set vm_network to the whole name of one")
    if not found and "/" in wanted:  # an inventory path, which terraform takes and vCenter's list does not show
        return wanted
    if not found:
        raise PortGroupError(f"none of the {len(names)} port groups on {switch} is {wanted!r} or ends in it. "
                             "Is it on this switch, and may this user see it?")
    logger.info(f"Port group: {found[0]} on {switch}" + ("" if found[0] == wanted else f" (found by {wanted})"))
    return found[0]
