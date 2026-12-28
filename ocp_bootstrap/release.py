"""Which OpenShift release a run installs, and what depends on it.

`openshift_version` (a minor, "5.0") picks the openshift-install binary and the RHCOS
template. The binary itself then says which release it is: it installs the release it
was built from, whatever its file name says.
"""
import re
import shutil
from dataclasses import dataclass
from typing import Any, Dict, List

from .utils import run_cmd

DEFAULT_MINOR = "4.20"

# Kubernetes of each minor this tool knows (`helm template --kube-version`).
KUBERNETES = {"4.20": "1.33.0", "4.21": "1.34.0", "4.22": "1.35.0", "5.0": "1.36.0"}

RELEASE_REPO = "quay.io/openshift-release-dev/ocp-release"

_MINOR = re.compile(r"\d+\.\d+")
_VERSION_LINE = re.compile(r"^\S+ v?(\d+\.\d+)(\.\S+)$", re.MULTILINE)


class ReleaseError(RuntimeError):
    """The configured release cannot be installed as configured."""


@dataclass(frozen=True)
class Release:
    version: str  # 5.0.6; only the minor when no binary was asked
    minor: str    # 5.0

    @property
    def component_repo(self) -> str:
        """Where the release's own images are: OpenShift 5 has a repository of its own."""
        return f"quay.io/openshift-release-dev/ocp-v{self.minor.split('.')[0]}.0-art-dev"


def _check_minor(value: Any, key: str) -> str:
    if not isinstance(value, str) or not _MINOR.fullmatch(value):
        raise ReleaseError(
            f'{key}: expected a minor version in quotes, such as "4.22" or "5.0", got {value!r} '
            "(without quotes YAML reads 4.20 as 4.2)"
        )
    return value


def select_installer(profile: Dict[str, Any]) -> None:
    """Fill in openshift_install_bin from openshift_version. A configured path stays."""
    minor = DEFAULT_MINOR
    if profile.get("openshift_version") is not None:
        minor = _check_minor(profile["openshift_version"], "openshift_version")
    if not profile.get("openshift_install_bin"):
        profile["openshift_install_bin"] = f"openshift-install-{minor}"


def detect_release(profile: Dict[str, Any]) -> Release:
    """The release openshift_install_bin installs; openshift_version, when set, must agree."""
    wanted = profile.get("openshift_version")
    binary = shutil.which(profile["openshift_install_bin"])
    if not binary:
        # Only with --skip-ignition: validate_prerequisites() refused every other run.
        minor = wanted or DEFAULT_MINOR
        return Release(version=minor, minor=minor)

    output = run_cmd([binary, "version"]).stdout
    match = _VERSION_LINE.search(output)
    if not match:
        raise ReleaseError(f"cannot read a version from `{binary} version`: {output[:200]!r}")
    minor = match[1]
    if wanted and wanted != minor:
        raise ReleaseError(
            f"openshift_version is {wanted}, but openshift_install_bin ({profile['openshift_install_bin']}) "
            f"installs {minor}{match[2]}: remove openshift_install_bin from the config, or correct one of them"
        )
    return Release(version=minor + match[2], minor=minor)


def select_vm_template(profile: Dict[str, Any], cluster_cfg: Dict[str, Any], minor: str) -> None:
    """Fill in vm_template from vm_templates. The cluster's own vm_template stays, and so
    does the site's when the site has no vm_templates."""
    templates = profile.get("vm_templates")
    if not templates or cluster_cfg.get("vm_template"):
        return
    by_minor = {_check_minor(key, "vm_templates"): name for key, name in templates.items()}
    if not by_minor.get(minor):
        raise ReleaseError(
            f"vm_templates has no RHCOS template for OpenShift {minor} (it has: {', '.join(sorted(by_minor))})"
        )
    profile["vm_template"] = by_minor[minor]


def unmirrored_repos(release: Release, image_mirrors: List[Dict[str, str]]) -> List[str]:
    """The release's source repositories no image_mirrors entry covers (a parent path covers)."""
    sources = [str(entry.get("source", "")).rstrip("/") for entry in image_mirrors or []]
    return [
        repo for repo in (RELEASE_REPO, release.component_repo)
        if not any(repo == source or repo.startswith(source + "/") for source in sources if source)
    ]
