import logging
import re
import shutil
import tempfile
from pathlib import Path
from typing import Dict, List

import yaml

from .constants import PULL_SECRET_FILE, TRUST_BUNDLE_FILE
from .release import RELEASE_REPO, Release, ReleaseError, binary_release, mirror_of
from .utils import run_cmd


def fetch_installer(
    release: Release, image_mirrors: List[Dict[str, str]], dest: Path, logger: logging.Logger
) -> str:
    """Take openshift-install out of the release in the site's mirror: every release holds its own.

    oc applies the mirrors to digests, never to tags, so the mirror itself is asked for the
    release's digest first. The binary is then taken by quay.io's name for that digest: oc
    writes the name into it, and it installs the release under it. That makes it the same
    binary as Red Hat's download, and nodes check the release's signature by that name.
    """
    mirror = mirror_of(RELEASE_REPO, image_mirrors)
    if not mirror:
        raise ReleaseError(f"the site profile's image_mirrors has no entry for {RELEASE_REPO}: openshift-install "
                           "comes only from the site's mirror, not from one the cluster config names")
    tag = f"{mirror}:{release.version}-x86_64"
    logger.info(f"=== Taking openshift-install {release.version} from {tag} (about 500 MB) ===")
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)

    login = ["-a", str(PULL_SECRET_FILE)]
    # Go adds the certificates in this folder to the system's own.
    env = {"SSL_CERT_DIR": str(TRUST_BUNDLE_FILE.parent)} if TRUST_BUNDLE_FILE.exists() else None
    try:
        digest = run_cmd(
            ["oc", "adm", "release", "info", *login, "-o", "jsonpath={.digest}", tag], logger=logger, env=env
        ).stdout.strip()
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise ReleaseError(f"no digest for {tag}: {digest[:200]!r}")
        with tempfile.TemporaryDirectory() as tmp:
            mirrors = Path(tmp) / "mirrors.yaml"
            mirrors.write_text(yaml.safe_dump({
                "apiVersion": "config.openshift.io/v1", "kind": "ImageDigestMirrorSet", "metadata": {"name": "site"},
                "spec": {"imageDigestMirrors": [{"source": e["source"], "mirrors": [e["mirror"]]} for e in image_mirrors]},
            }))
            run_cmd(["oc", "adm", "release", "extract", *login, f"--idms-file={mirrors}", "--command=openshift-install",
                     f"--to={dest}", f"{RELEASE_REPO}@{digest}"], logger=logger, env=env)
    except RuntimeError as e:
        raise ReleaseError(
            f"cannot take openshift-install from the mirror. Is OpenShift {release.version} mirrored as {tag}, with "
            f"all of its images from the same pass, and does {PULL_SECRET_FILE.name} have a login for that registry? "
            f"If the mirror has another {release.minor} release, name it exactly in openshift_version. {e}"
        ) from e

    binary = str(dest / "openshift-install")
    found = binary_release(binary)
    if found != release:
        raise ReleaseError(f"{tag} holds the openshift-install of {found.version}, not of {release.version}")
    return binary


def create_manifests(install_bin: str, install_dir: Path, logger: logging.Logger) -> None:
    """Run openshift-install create manifests."""
    logger.info("=== Creating OpenShift manifests ===")
    run_cmd([install_bin, "create", "manifests", f"--dir={install_dir}"], logger=logger)
    logger.info("Manifests created successfully")


def create_ignition_configs(
    install_bin: str,
    install_dir: Path,
    ignition_dir: Path,
    logger: logging.Logger,
) -> None:
    """Run openshift-install create ignition-configs and copy outputs."""
    logger.info("=== Creating ignition configs ===")
    run_cmd(
        [install_bin, "create", "ignition-configs", f"--dir={install_dir}"],
        logger=logger,
    )

    ignition_dir.mkdir(parents=True, exist_ok=True)
    for ign_file in install_dir.glob("*.ign"):
        dest = ignition_dir / ign_file.name
        shutil.copy2(ign_file, dest)
        logger.info(f"Copied {ign_file.name} -> {dest}")

    auth_src = install_dir / "auth"
    auth_dst = ignition_dir.parent / "auth"
    if auth_src.exists():
        if auth_dst.exists():
            shutil.rmtree(auth_dst)
        shutil.copytree(auth_src, auth_dst)
        logger.info(f"Copied auth directory -> {auth_dst}")
