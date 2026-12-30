"""Which OpenShift release a run installs, and what depends on it.

`openshift_version` names it: exactly ("4.22.30"), or as a minor ("4.22") for the release
RELEASES has for it. That release's own openshift-install comes from the site's mirror
(installer.fetch_installer). A binary of your own (`openshift_install_bin`) says itself
which release it installs.
"""
import re
import shutil
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .utils import run_cmd

DEFAULT_MINOR = "4.20"

# The release a minor alone stands for. CI tests exactly these (OCP_VERSIONS in image.yml).
RELEASES = {"4.20": "4.20.51", "4.22": "4.22.27", "5.0": "5.0.6"}

# Kubernetes of each minor this tool knows (`helm template --kube-version`).
KUBERNETES = {"4.20": "1.33.0", "4.21": "1.34.0", "4.22": "1.35.0", "5.0": "1.36.0"}

RELEASE_REPO = "quay.io/openshift-release-dev/ocp-release"

_MINOR = re.compile(r"\d+\.\d+")
_VERSION = re.compile(r"(\d+\.\d+)(\.\d+(-[0-9A-Za-z.-]+)?)?")
_VERSION_LINE = re.compile(r"^\S+ v?(\d+\.\d+)(\.\S+)$", re.MULTILINE)


class ReleaseError(RuntimeError):
    """The configured release cannot be installed as configured."""


@dataclass(frozen=True)
class Release:
    version: str  # 5.0.6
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


def asked_release(profile: Dict[str, Any]) -> Release:
    """The release openshift_version names."""
    value = profile.get("openshift_version")
    if value is None:
        value = DEFAULT_MINOR
    match = _VERSION.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise ReleaseError(
            f'openshift_version: expected a version in quotes, such as "4.22" or "4.22.27", got {value!r} '
            "(without quotes YAML reads 4.20 as 4.2)"
        )
    version = value if match[2] else RELEASES.get(match[1])
    if not version:
        raise ReleaseError(
            f'openshift_version "{value}": name the exact release in your mirror, such as "{value}.9" '
            f"(a minor alone works for {', '.join(RELEASES)})"
        )
    return Release(version=version, minor=match[1])


def binary_release(binary: str) -> Release:
    """The release an openshift-install installs: the one it was built from, whatever its file name says."""
    output = run_cmd([binary, "version"]).stdout
    match = _VERSION_LINE.search(output)
    if not match:
        raise ReleaseError(f"cannot read a version from `{binary} version`: {output[:200]!r}")
    return Release(version=match[1] + match[2], minor=match[1])


def choose_release(profile: Dict[str, Any]) -> Release:
    """The configured openshift_install_bin's release, which openshift_version must agree with; else the asked one."""
    binary = shutil.which(profile.get("openshift_install_bin") or "")
    if not binary:
        return asked_release(profile)
    found = binary_release(binary)
    wanted = profile.get("openshift_version")
    if wanted is not None and wanted not in (found.minor, found.version):
        raise ReleaseError(
            f"openshift_version is {wanted}, but openshift_install_bin ({profile['openshift_install_bin']}) "
            f"installs {found.version}: remove openshift_install_bin from the config, or correct one of them"
        )
    return found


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


def mirror_of(repo: str, image_mirrors: List[Dict[str, str]]) -> Optional[str]:
    """Where image_mirrors has `repo`. An entry for a parent path covers it; the most specific entry wins."""
    pairs = [(str(e.get("source", "")).rstrip("/"), str(e.get("mirror", "")).rstrip("/")) for e in image_mirrors]
    for source, mirror in sorted(pairs, key=lambda pair: len(pair[0]), reverse=True):
        if source and (repo == source or repo.startswith(source + "/")):
            return mirror + repo[len(source):]
    return None


def unmirrored_repos(release: Release, image_mirrors: List[Dict[str, str]]) -> List[str]:
    """The release's source repositories no image_mirrors entry covers."""
    return [repo for repo in (RELEASE_REPO, release.component_repo) if mirror_of(repo, image_mirrors) is None]
