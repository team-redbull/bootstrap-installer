"""The cluster's network plugin: OVN-Kubernetes (OpenShift's own) or open-source Cilium.

OVN-Kubernetes is part of the release; one manifest moves its join subnet. Cilium is not:
its Helm chart (cilium/) is rendered here into day-0 manifests, which the bootstrap node
applies like the release's own. The nodes become Ready once its agents run.
"""
import logging
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List

import yaml

from .constants import CILIUM_CHART
from .release import KUBERNETES, Release
from .utils import run_cmd

OVN = "OVNKubernetes"
CILIUM = "Cilium"

# The Cluster Network Operator reads this file next to the installer's 02-config.
_OPERATOR_CONFIG = "cluster-network-03-config.yml"

# Cilium replaces kube-proxy, which OpenShift runs for every third-party plugin otherwise.
_NO_KUBE_PROXY = """\
apiVersion: operator.openshift.io/v1
kind: Network
metadata:
  name: cluster
spec:
  deployKubeProxy: false
"""

# Run-level 0: no SCC admission, which is not there yet when the agents must start.
_NAMESPACE = """\
apiVersion: v1
kind: Namespace
metadata:
  name: cilium
  annotations:
    openshift.io/node-selector: ""
  labels:
    name: cilium
    openshift.io/run-level: "0"
    openshift.io/cluster-monitoring: "true"
    pod-security.kubernetes.io/enforce: privileged
    pod-security.kubernetes.io/audit: privileged
    pod-security.kubernetes.io/warn: privileged
    security.openshift.io/scc.podSecurityLabelSync: "false"
"""


class CniError(RuntimeError):
    """The configured network plugin cannot be installed as configured."""


def network_type(profile: Dict[str, Any]) -> str:
    """install-config's networkType, from the `cni` key (OVN-Kubernetes when unset)."""
    value = str(profile.get("cni") or OVN)
    for known in (OVN, CILIUM):
        if value.lower() == known.lower():
            return known
    raise CniError(f"cni: {value!r} is not supported, use {OVN} or {CILIUM}")


def check_cni(profile: Dict[str, Any], release: Release) -> None:
    """What the plugin needs, before anything is allocated or created."""
    if network_type(profile) != CILIUM:
        return
    if not profile.get("cilium_image_registry"):
        raise CniError(
            "cni: Cilium needs cilium_image_registry, the mirror prefix that holds cilium/* "
            "(e.g. mirror.registry.example.local:5000)"
        )
    profile["cilium_image_registry"] = str(profile["cilium_image_registry"]).rstrip("/")
    if release.minor not in KUBERNETES:
        raise CniError(f"cni: Cilium is not known to work on OpenShift {release.minor} ({', '.join(KUBERNETES)} are)")
    if not isinstance(profile.get("cilium_values") or {}, dict):
        raise CniError("cilium_values: expected a mapping of Helm values")


def inject_ovn(manifest: Path, install_dir: Path, logger: logging.Logger) -> None:
    """Add the v4InternalSubnet manifest to the installer's."""
    target = install_dir / "manifests" / _OPERATOR_CONFIG
    shutil.copy2(manifest, target)
    logger.info(f"Injected v4InternalSubnet manifest -> {target}")


def inject_cilium(
    values: Path, profile: Dict[str, Any], release: Release, install_dir: Path, logger: logging.Logger
) -> None:
    """Render the Cilium chart into the installer's manifests, one object per file."""
    manifests = install_dir / "manifests"
    (manifests / _OPERATOR_CONFIG).write_text(_NO_KUBE_PROXY)
    (manifests / "cluster-network-05-cilium-ns.yaml").write_text(_NAMESPACE)

    cmd = [
        profile.get("helm_bin", "helm"), "template", "cilium", str(CILIUM_CHART),
        "--namespace", "cilium", "--kube-version", KUBERNETES[release.minor], "-f", str(values),
    ]
    if profile.get("cilium_values"):
        extra = values.with_name("cilium-values-extra.yaml")
        extra.write_text(yaml.safe_dump(profile["cilium_values"], sort_keys=False))
        cmd += ["-f", str(extra)]
    # No logger: the output holds Hubble's private keys, and run_cmd logs what it captures.
    objects = _split(run_cmd(cmd).stdout)

    images = sorted({image for text in objects for image in _images(yaml.safe_load(text))})
    registry = profile["cilium_image_registry"] + "/"
    outside = [image for image in images if not image.startswith(registry)]
    if outside:
        raise CniError(f"Cilium images outside {registry} (check cilium_values): {', '.join(outside)}")

    for number, text in enumerate(objects, start=1):
        (manifests / f"cluster-network-06-cilium-{number:04d}.yaml").write_text(text)
    logger.info(f"Injected {len(objects)} Cilium manifests -> {manifests}")
    for image in images:
        logger.info(f"  must be in the mirror: {image}")


def _split(rendered: str) -> List[str]:
    """`helm template` output as one text per object, without the empty documents."""
    documents = re.split(r"^---.*\n", rendered, flags=re.MULTILINE)
    return [text for text in documents if yaml.safe_load(text)]


def _images(node: Any) -> List[str]:
    """Every container image an object names."""
    if isinstance(node, list):
        return [image for item in node for image in _images(item)]
    if not isinstance(node, dict):
        return []
    found = [node["image"]] if isinstance(node.get("image"), str) else []
    return found + [image for value in node.values() for image in _images(value)]
