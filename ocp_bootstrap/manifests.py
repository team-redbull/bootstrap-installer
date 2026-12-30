"""What every cluster gets besides the release's own manifests, whatever its network plugin.

Written between `create manifests` and `create ignition-configs`: openshift-install takes every
file of manifests/ and openshift/ into the bootstrap's ignition, one object per file.
"""
import base64
import logging
import re
from pathlib import Path
from typing import List

import yaml

from .constants import ARGOCD_ACCOUNT_FILE

# RHCOS ships one that names time servers on the internet.
_CHRONY_CONF = "/etc/chrony.conf"
_ROLES = ("master", "worker")


def split_objects(text: str) -> List[str]:
    """A YAML file as one text per object, without the empty documents."""
    return [document for document in re.split(r"^---.*\n", text, flags=re.MULTILINE) if yaml.safe_load(document)]


def inject_chrony_configs(chrony_conf: Path, install_dir: Path, logger: logging.Logger) -> None:
    """A MachineConfig per role with the site's chrony.conf (infra nodes are workers).

    In openshift/, where the installer's own MachineConfigs are: the bootstrap renders them
    into the first configuration, so a node has the right servers from its first boot."""
    encoded = base64.b64encode(chrony_conf.read_bytes()).decode()
    for role in _ROLES:
        name = f"99-{role}-chrony"
        (install_dir / "openshift" / f"{name}.yaml").write_text(yaml.safe_dump({
            "apiVersion": "machineconfiguration.openshift.io/v1",
            "kind": "MachineConfig",
            "metadata": {"name": name, "labels": {"machineconfiguration.openshift.io/role": role}},
            "spec": {"config": {
                "ignition": {"version": "3.2.0"},
                "storage": {"files": [{
                    "path": _CHRONY_CONF,
                    "mode": 0o644,
                    "overwrite": True,
                    "contents": {"source": f"data:text/plain;charset=utf-8;base64,{encoded}"},
                }]},
            }},
        }, sort_keys=False))
    logger.info(f"Injected chrony MachineConfigs for {' and '.join(_ROLES)} -> {install_dir / 'openshift'}")


def inject_argocd_serviceaccount(install_dir: Path, logger: logging.Logger) -> None:
    """argocd-manager, its token and its cluster-admin binding, for the hub that will manage the cluster."""
    manifests = install_dir / "manifests"
    # Numbered: the bootstrap creates them in the order of their file names.
    for number, text in enumerate(split_objects(ARGOCD_ACCOUNT_FILE.read_text()), start=1):
        (manifests / f"cluster-argocd-{number:02d}.yaml").write_text(text)
    logger.info(f"Injected the argocd-manager ServiceAccount -> {manifests}")
