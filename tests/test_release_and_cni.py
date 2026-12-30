"""The choices made before anything is created: which release, template, mirror and network plugin."""
import logging
import re
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ocp_bootstrap import cli, cni, installer, release, site  # noqa: E402
from ocp_bootstrap.release import Release, ReleaseError  # noqa: E402

LOG = logging.getLogger("test")
V4 = {"source": "quay.io/openshift-release-dev/ocp-v4.0-art-dev"}
RELEASE = {"source": "quay.io/openshift-release-dev/ocp-release"}


def own_binary(tmp_path, version: str) -> str:
    path = tmp_path / "openshift-install"
    path.write_text(f"#!/bin/sh\necho \"$0 {version}\"\necho 'built from commit abc'\n")
    path.chmod(0o755)
    return str(path)


@pytest.mark.parametrize("asked, version, minor", [
    (None, release.RELEASES["4.20"], "4.20"),
    ("5.0", release.RELEASES["5.0"], "5.0"),
    ("4.22.30", "4.22.30", "4.22"),       # a newer one than this tool knows: no new image needed
    ("4.21.40", "4.21.40", "4.21"),       # a minor RELEASES does not have
    ("5.1.0-rc.2", "5.1.0-rc.2", "5.1"),
])
def test_the_version_names_the_release(asked, version, minor):
    assert release.choose_release({"openshift_version": asked}) == Release(version, minor)


@pytest.mark.parametrize("value", [4.2, 5.0, "5", "latest", "4.22.27-x86_64 "])
def test_a_version_that_is_not_a_quoted_release_is_refused(value):
    with pytest.raises(ReleaseError, match="in quotes"):
        release.choose_release({"openshift_version": value})


def test_a_minor_with_no_known_release_asks_for_the_exact_one():
    with pytest.raises(ReleaseError, match="name the exact release"):
        release.choose_release({"openshift_version": "4.21"})


def test_ci_tests_the_releases_a_minor_stands_for():
    workflow = (Path(__file__).parent.parent / ".github/workflows/image.yml").read_text()
    assert re.search(r'OCP_VERSIONS: "(.*)"', workflow)[1].split() == list(release.RELEASES.values())


@pytest.mark.parametrize("asked", [None, "5.0", "5.0.6"])
def test_a_binary_of_your_own_says_which_release_it_installs(tmp_path, asked):
    profile = {"openshift_version": asked, "openshift_install_bin": own_binary(tmp_path, "5.0.6")}
    assert release.choose_release(profile) == Release("5.0.6", "5.0")


@pytest.mark.parametrize("asked", ["5.0", "4.20.50"])
def test_a_binary_of_another_version_than_asked_for_is_refused(tmp_path, asked):
    profile = {"openshift_version": asked, "openshift_install_bin": own_binary(tmp_path, "v4.20.51")}
    with pytest.raises(ReleaseError, match="installs 4.20.51"):
        release.choose_release(profile)


DIGEST = "sha256:" + "a" * 64
MIRRORS = [{"source": "quay.io/openshift-release-dev", "mirror": "m:5000/all"},
           {"source": release.RELEASE_REPO, "mirror": "m:5000/ocp/release/"}]


@pytest.fixture
def fake_oc(tmp_path, monkeypatch):
    """An `oc` that answers like the mirror `holds` describes; each call's arguments, environment and mirror file."""
    calls, holds = [], {"digest": DIGEST, "version": "5.0.6"}

    def run(cmd, logger=None, env=None):
        if cmd[0] != "oc":  # the binary's own `version`
            return type("R", (), {"stdout": f"{cmd[0]} {holds['version']}\n"})
        idms = [a.split("=", 1)[1] for a in cmd if a.startswith("--idms-file=")]
        calls.append((cmd[3], cmd, env, yaml.safe_load(Path(idms[0]).read_text()) if idms else None))
        return type("R", (), {"stdout": holds["digest"] + "\n"})

    for module in (installer, release):
        monkeypatch.setattr(module, "run_cmd", run)
    monkeypatch.setattr(installer, "TRUST_BUNDLE_FILE", tmp_path / "config" / "additional-trust-bundle.pem")
    return calls, holds


def fetch(tmp_path) -> str:
    return installer.fetch_installer(Release("5.0.6", "5.0"), MIRRORS, tmp_path / "bin", LOG)


def test_the_installer_comes_from_the_mirror_under_quays_name(tmp_path, fake_oc):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "left-over").touch()

    assert fetch(tmp_path) == str(tmp_path / "bin" / "openshift-install")

    (info, extract), _ = fake_oc
    assert (info[0], info[1][-1]) == ("info", "m:5000/ocp/release:5.0.6-x86_64")  # the most specific entry
    assert (extract[0], extract[1][-1]) == ("extract", f"{release.RELEASE_REPO}@{DIGEST}")
    assert extract[3]["spec"]["imageDigestMirrors"][0] == {"source": MIRRORS[0]["source"], "mirrors": ["m:5000/all"]}
    assert not (tmp_path / "bin" / "left-over").exists()


@pytest.mark.parametrize("has_bundle", [False, True])
def test_the_trust_bundle_is_added_when_there_is_one(tmp_path, fake_oc, has_bundle):
    if has_bundle:
        installer.TRUST_BUNDLE_FILE.parent.mkdir()
        installer.TRUST_BUNDLE_FILE.touch()
    fetch(tmp_path)
    wanted = {"SSL_CERT_DIR": str(tmp_path / "config")} if has_bundle else None
    assert [call[2] for call in fake_oc[0]] == [wanted, wanted]


def test_the_installer_never_comes_from_a_mirror_the_cluster_config_names(tmp_path, monkeypatch, fake_oc):
    """The run executes it next to the vCenter password, and a request writes that config."""
    monkeypatch.setattr(site, "DEFAULTS_FILE", tmp_path / "none.yaml")
    monkeypatch.setattr(site, "SITES_DIR", tmp_path)
    config = tmp_path / "cluster.yaml"
    config.write_text(yaml.safe_dump({"cluster_name": "c", "site": "s",
                                      "image_mirrors": [{"source": release.RELEASE_REPO, "mirror": "evil:5000/x"}]}))
    args = type("Args", (), {"config": str(config), "work_dir": str(tmp_path), "skip_ignition": False})

    def run(site_profile):
        (tmp_path / "s.yaml").write_text(yaml.safe_dump(site_profile))
        ctx = cli._build_context(args)
        ctx.release = Release("5.0.6", "5.0")
        cli._run_installer(ctx, args)

    run({"image_mirrors": MIRRORS})
    assert fake_oc[0] and "evil" not in str(fake_oc[0])

    fake_oc[0].clear()
    with pytest.raises(SystemExit):
        run({})
    assert not fake_oc[0]


@pytest.mark.parametrize("wrong, message", [
    ({"digest": ""}, "Is OpenShift 5.0.6 mirrored as m:5000/ocp/release:5.0.6-x86_64"),
    ({"version": "5.0.5"}, "holds the openshift-install of 5.0.5"),
])
def test_a_mirror_without_that_release_stops_the_run(tmp_path, fake_oc, wrong, message):
    fake_oc[1].update(wrong)
    with pytest.raises(ReleaseError, match=message):
        fetch(tmp_path)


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
