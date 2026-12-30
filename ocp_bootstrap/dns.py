"""The DNS records around the API.

Terraform adds api and api-int (vsphere/api_a_record): one A record per control plane node,
and one for the bootstrap node, which serves the API until the control plane does. The
bootstrap's are taken out here once its job is done. The records of the ingress are not this
tool's: ingress_records() says what they must be.
"""
import logging
import time
from pathlib import Path
from typing import List

from .utils import run_cmd

_WAIT_SECONDS = 30
_ATTEMPTS = 10


def ingress_records(cluster_domain: str, infra_ips: List[str]) -> str:
    """What must exist before the cluster becomes Available (its console and login are under *.apps)."""
    lines = [f"  avi.{cluster_domain}      A      {ip}" for ip in infra_ips]
    lines.append(f"  ingress.{cluster_domain}  CNAME  avi.{cluster_domain}")
    lines.append(f"  *.apps.{cluster_domain}   CNAME  ingress.{cluster_domain}")
    return "\n".join(lines)


def _bootstrap_is_done(kubeconfig: Path) -> bool:
    """The mark the bootstrap node leaves when the control plane runs without it
    (`openshift-install wait-for bootstrap-complete` waits for the same one)."""
    try:
        result = run_cmd(["oc", "get", "configmap", "bootstrap", "-n", "kube-system", "--request-timeout=20s",
                          "-o", "jsonpath={.data.status}"], env={"KUBECONFIG": str(kubeconfig)})
    except RuntimeError:  # not there yet, or an API call that failed: asked again
        return False
    return result.stdout.strip() == "complete"


def drop_bootstrap_records(
    cluster_domain: str,
    bootstrap_ip: str,
    kubeconfig: Path,
    logger: logging.Logger,
    update_server: str = "",
) -> bool:
    """Take the bootstrap's address out of api and api-int, once the bootstrap is done.

    Never fails the run: the cluster is installed, and what is left is two records. The error
    in the log has the command that removes them.
    """
    logger.info(f"=== Removing the bootstrap ({bootstrap_ip}) from api and api-int ===")
    update = f"server {update_server}\n" if update_server else ""
    update += "".join(f"update delete {name}.{cluster_domain} A {bootstrap_ip}\n" for name in ("api", "api-int")) + "send\n"
    problem = ""
    for attempt in range(_ATTEMPTS):
        if attempt:
            time.sleep(_WAIT_SECONDS)
        if not _bootstrap_is_done(kubeconfig):
            problem = "the bootstrap is not done (ConfigMap kube-system/bootstrap does not say complete)"
            continue
        try:
            run_cmd(["nsupdate", "-v", "-d"], logger=logger, stdin=update)
        except RuntimeError as e:
            problem = str(e)
            continue
        logger.info("Removed: api and api-int have the control plane's addresses only. The bootstrap VM can be deleted")
        return True
    logger.error(f"api and api-int still have the bootstrap's address: {problem}")
    logger.error("When the bootstrap is done, run: printf '" + update.replace("\n", "\\n") + "' | nsupdate -v")
    return False
