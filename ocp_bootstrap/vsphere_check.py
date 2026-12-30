import logging
from typing import Any, Dict, Union

import requests

from .constants import TRUST_BUNDLE_FILE

REST_TIMEOUT = 15

# vCenter TLS verification: use the trust bundle if configured, else the system
# trust store (verify=True). Only skips verification if the operator explicitly
# opts in via vsphere_insecure_skip_verify — never silently.
VerifyArg = Union[bool, str]


def tls_verify(profile: Dict[str, Any], logger: logging.Logger) -> VerifyArg:
    if profile.get("vsphere_insecure_skip_verify"):
        logger.warning("vsphere_insecure_skip_verify=true — skipping vCenter TLS verification")
        return False
    if TRUST_BUNDLE_FILE.exists():
        logger.info(f"Verifying vCenter TLS against {TRUST_BUNDLE_FILE}")
        return str(TRUST_BUNDLE_FILE)
    logger.info("Verifying vCenter TLS against system trust store")
    return True


class VSphereTagCheckError(Exception):
    pass


def login(server: str, user: str, password: str, verify: VerifyArg) -> str:
    resp = requests.post(
        f"https://{server}/rest/com/vmware/cis/session",
        auth=(user, password),
        verify=verify,
        timeout=REST_TIMEOUT,
    )
    resp.raise_for_status()
    return resp.json()["value"]


def get(server: str, session_id: str, path: str, verify: VerifyArg) -> Any:
    resp = requests.get(
        f"https://{server}{path}",
        headers={"vmware-api-session-id": session_id},
        verify=verify,
        timeout=REST_TIMEOUT,
    )
    resp.raise_for_status()
    return resp.json()["value"]


def _post_action(server: str, session_id: str, path: str, action: str, verify: VerifyArg) -> Any:
    resp = requests.post(
        f"https://{server}{path}?~action={action}",
        headers={"vmware-api-session-id": session_id},
        verify=verify,
        timeout=REST_TIMEOUT,
    )
    resp.raise_for_status()
    return resp.json()["value"]


def datacenter_id(server: str, session_id: str, name: str, verify: VerifyArg) -> str:
    found = get(server, session_id, f"/rest/vcenter/datacenter?filter.names={name}", verify)
    if not found:
        raise VSphereTagCheckError(f"Datacenter '{name}' not found")
    return found[0]["datacenter"]


def check_required_tag(profile: Dict[str, Any], logger: logging.Logger) -> None:
    """Fail fast if the target compute cluster is missing the required tag.

    No-op if vsphere_required_tag_name is unset — this replaces the Terraform
    precondition in vsphere/main.tf, which referenced a non-existent .tags
    attribute on data.vsphere_compute_cluster (the provider has no reverse
    tag-lookup data source). Uses the vCenter REST tagging API directly since
    tag associations aren't exposed via pyVmomi.
    """
    tag_name = profile.get("vsphere_required_tag_name", "")
    if not tag_name:
        return

    tag_category = profile.get("vsphere_required_tag_category", "")
    server = profile["vcenter"]
    user = profile["vcenter_user"]
    password = profile["vcenter_password"]
    cluster_name = profile["vsphere_cluster"]
    datacenter_name = profile["datacenter"]

    logger.info(f"=== Checking vSphere tag guard ({tag_category}/{tag_name}) ===")
    verify = tls_verify(profile, logger)
    try:
        session_id = login(server, user, password, verify)
    except requests.exceptions.SSLError as e:
        raise VSphereTagCheckError(
            f"The certificate of vCenter {server} is not trusted: put its CA in {TRUST_BUNDLE_FILE.name}, or set "
            f"vsphere_insecure_skip_verify: true in the site profile. {e}") from e

    dc_id = datacenter_id(server, session_id, datacenter_name, verify)

    clusters = get(
        server, session_id,
        f"/rest/vcenter/cluster?filter.names={cluster_name}&filter.datacenters={dc_id}",
        verify,
    )
    if not clusters:
        raise VSphereTagCheckError(f"Cluster '{cluster_name}' not found in datacenter '{datacenter_name}'")
    cluster_id = clusters[0]["cluster"]

    category_id = None
    for cid in get(server, session_id, "/rest/com/vmware/cis/tagging/category", verify):
        detail = get(server, session_id, f"/rest/com/vmware/cis/tagging/category/id:{cid}", verify)
        if detail["name"] == tag_category:
            category_id = cid
            break
    if category_id is None:
        raise VSphereTagCheckError(f"Tag category '{tag_category}' not found")

    tag_id = None
    for tid in get(server, session_id, "/rest/com/vmware/cis/tagging/tag", verify):
        detail = get(server, session_id, f"/rest/com/vmware/cis/tagging/tag/id:{tid}", verify)
        if detail["name"] == tag_name and detail["category_id"] == category_id:
            tag_id = tid
            break
    if tag_id is None:
        raise VSphereTagCheckError(f"Tag '{tag_name}' not found in category '{tag_category}'")

    attached = _post_action(
        server, session_id,
        f"/rest/com/vmware/cis/tagging/tag-association/id:{tag_id}",
        "list-attached-objects",
        verify,
    )
    attached_ids = {obj["id"] for obj in attached}
    if cluster_id not in attached_ids:
        raise VSphereTagCheckError(
            f"Cluster '{cluster_name}' does not have required tag '{tag_name}' "
            f"(category '{tag_category}'). Provisioning aborted."
        )

    logger.info(f"Tag guard passed: cluster '{cluster_name}' has tag '{tag_name}'")
