"""The choices made before anything is created: which release, template, mirror and network plugin."""
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ocp_bootstrap import cni, release  # noqa: E402
from ocp_bootstrap.release import Release, ReleaseError  # noqa: E402

LOG = logging.getLogger("test")
V4 = {"source": "quay.io/openshift-release-dev/ocp-v4.0-art-dev"}
RELEASE = {"source": "quay.io/openshift-release-dev/ocp-release"}


def installer(tmp_path, version: str) -> str:
    path = tmp_path / "openshift-install"
    path.write_text(f"#!/bin/sh\necho \"$0 {version}\"\necho 'built from commit abc'\n")
    path.chmod(0o755)
    return str(path)


@pytest.mark.parametrize("config, binary", [
    ({}, "openshift-install-4.20"),
    ({"openshift_version": "5.0"}, "openshift-install-5.0"),
    ({"openshift_install_bin": "/x/openshift-install-4.21"}, "/x/openshift-install-4.21"),
])
def test_the_version_picks_the_binary_and_a_configured_path_stays(config, binary):
    release.select_installer(config)
    assert config["openshift_install_bin"] == binary


@pytest.mark.parametrize("value", [4.2, 5.0, "5", "5.0.6", "latest"])
def test_a_version_that_is_not_a_quoted_minor_is_refused(value):
    with pytest.raises(ReleaseError, match="in quotes"):
        release.select_installer({"openshift_version": value})


def test_the_binary_says_which_release_it_installs(tmp_path):
    found = release.detect_release({"openshift_install_bin": installer(tmp_path, "5.0.6")})
    assert (found.version, found.minor) == ("5.0.6", "5.0")


def test_a_binary_of_another_version_than_asked_for_is_refused(tmp_path):
    profile = {"openshift_version": "5.0", "openshift_install_bin": installer(tmp_path, "v4.20.51")}
    with pytest.raises(ReleaseError, match="installs 4.20.51"):
        release.detect_release(profile)


TEMPLATES = {"4.22": "rhcos-422", "5.0": "rhcos-500"}


@pytest.mark.parametrize("site, cluster, template", [
    ({"vm_template": "one"}, {}, "one"),
    ({"vm_templates": TEMPLATES}, {}, "rhcos-500"),
    ({"vm_templates": TEMPLATES, "vm_template": "one"}, {}, "rhcos-500"),
    ({"vm_templates": TEMPLATES}, {"vm_template": "mine"}, "mine"),
])
def test_the_vm_template_follows_the_version_unless_the_cluster_names_one(site, cluster, template):
    profile = {**site, **cluster}
    release.select_vm_template(profile, cluster, "5.0")
    assert profile["vm_template"] == template


@pytest.mark.parametrize("templates", [{"4.22": "rhcos-422"}, {5.0: "rhcos-500"}])
def test_a_version_without_a_template_is_refused(templates):
    with pytest.raises(ReleaseError, match="vm_templates"):
        release.select_vm_template({"vm_templates": templates}, {}, "5.0")


def test_openshift_5_needs_a_mirror_of_its_own_repository():
    five, four = Release("5.0.6", "5.0"), Release("4.22.27", "4.22")
    assert release.unmirrored_repos(four, [RELEASE, V4]) == []
    assert release.unmirrored_repos(five, [RELEASE, V4]) == ["quay.io/openshift-release-dev/ocp-v5.0-art-dev"]
    assert release.unmirrored_repos(five, [{"source": "quay.io/openshift-release-dev"}]) == []
    assert release.unmirrored_repos(five, [{"source": "quay.io/openshift"}]) == [
        release.RELEASE_REPO, "quay.io/openshift-release-dev/ocp-v5.0-art-dev"]


@pytest.mark.parametrize("value, expected", [
    (None, "OVNKubernetes"), ("ovnkubernetes", "OVNKubernetes"), ("cilium", "Cilium")])
def test_the_network_plugin(value, expected):
    assert cni.network_type({"cni": value}) == expected


def test_an_unknown_network_plugin_is_refused():
    with pytest.raises(cni.CniError, match="Calico"):
        cni.network_type({"cni": "Calico"})


@pytest.mark.parametrize("config, minor, message", [
    ({}, "5.0", "cilium_image_registry"),
    ({"cilium_image_registry": "m:5000"}, "4.16", "4.16"),
    ({"cilium_image_registry": "m:5000", "cilium_values": "tunnelPort=1"}, "5.0", "mapping"),
])
def test_cilium_without_what_it_needs_is_refused(config, minor, message):
    with pytest.raises(cni.CniError, match=message):
        cni.check_cni({"cni": "Cilium", **config}, Release(minor, minor))


def test_ovn_needs_nothing_and_runs_on_any_release():
    cni.check_cni({}, Release("4.16.1", "4.16"))


def test_a_cilium_image_from_outside_the_mirror_stops_the_run(tmp_path, monkeypatch):
    rendered = (
        "---\n# Source: a comment only\n---\nkind: Secret\nmetadata: {name: s}\n"
        "---\nkind: DaemonSet\nspec:\n  containers:\n  - image: m:5000/cilium/cilium:v1\n  - image: quay.io/x:v1\n"
    )
    monkeypatch.setattr(cni, "run_cmd", lambda cmd: type("R", (), {"stdout": rendered}))
    (tmp_path / "manifests").mkdir()
    values = tmp_path / "cilium-values.yaml"
    profile = {"cilium_image_registry": "m:5000"}
    with pytest.raises(cni.CniError, match="quay.io/x:v1"):
        cni.inject_cilium(values, profile, Release("5.0.6", "5.0"), tmp_path, LOG)

    rendered = rendered.replace("quay.io/x", "m:5000/x")
    cni.inject_cilium(values, profile, Release("5.0.6", "5.0"), tmp_path, LOG)
    written = sorted(p.name for p in (tmp_path / "manifests").glob("*06-cilium*"))
    assert written == ["cluster-network-06-cilium-0001.yaml", "cluster-network-06-cilium-0002.yaml"]
