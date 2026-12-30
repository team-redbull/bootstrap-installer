"""What every cluster gets besides the release's manifests: chrony, the MTU, Argo CD's account."""
import base64
import logging
import sys
from pathlib import Path

import pytest
import yaml
from jinja2 import Environment, FileSystemLoader

sys.path.insert(0, str(Path(__file__).parent.parent))
from ocp_bootstrap import manifests  # noqa: E402
from ocp_bootstrap.constants import TEMPLATES_DIR  # noqa: E402
from ocp_bootstrap.validate_inputs import node_setting_problems  # noqa: E402

LOG = logging.getLogger("test")
CHRONY = """\
server ntp1.example.test iburst
server 10.0.0.12 iburst
driftfile /var/lib/chrony/drift
makestep 1.0 3
rtcsync
logdir /var/log/chrony
"""


def render(template: str, **values) -> str:
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)), keep_trailing_newline=True)
    return env.get_template(template).render(**values)


def test_masters_and_workers_get_the_sites_time_servers(tmp_path):
    (tmp_path / "openshift").mkdir()
    conf = tmp_path / "chrony.conf"
    conf.write_text(render("chrony.conf.j2", ntp_servers=["ntp1.example.test", "10.0.0.12"]))
    assert conf.read_text() == CHRONY
    manifests.inject_chrony_configs(conf, tmp_path, LOG)
    for role in ("master", "worker"):
        config = yaml.safe_load((tmp_path / "openshift" / f"99-{role}-chrony.yaml").read_text())
        assert config["metadata"]["labels"] == {"machineconfiguration.openshift.io/role": role}
        (file,) = config["spec"]["config"]["storage"]["files"]
        assert (file["path"], file["mode"], file["overwrite"]) == ("/etc/chrony.conf", 0o644, True)
        assert base64.b64decode(file["contents"]["source"].partition("base64,")[2]).decode() == CHRONY


@pytest.mark.parametrize(("node", "pods"), [(9000, 8900), (1500, 1400)])
def test_the_pods_mtu_follows_the_nodes(node, pods):
    network = yaml.safe_load(render("ovn-mtu-configuration.yaml.j2", node_mtu=node))["spec"]["defaultNetwork"]
    assert network == {"type": "OVNKubernetes", "ovnKubernetesConfig": {"mtu": pods, "v4InternalSubnet": "100.65.0.0/16"}}


def test_argocds_account_comes_before_its_token(tmp_path):
    """One object per file, and the API server deletes a token Secret whose ServiceAccount is missing."""
    (tmp_path / "manifests").mkdir()
    manifests.inject_argocd_serviceaccount(tmp_path, LOG)
    objects = [yaml.safe_load(p.read_text()) for p in sorted((tmp_path / "manifests").iterdir())]
    # The names create-upi-cluster looks for before it would make them itself.
    assert [(o["kind"], o["metadata"]["name"]) for o in objects] == [
        ("ServiceAccount", "argocd-manager"), ("Secret", "argocd-manager-token"),
        ("ClusterRoleBinding", "argocd-manager-cluster-admin")]


@pytest.mark.parametrize(("profile", "named"), [
    ({}, []),
    ({"ntp_servers": ["ntp1.example.test", "10.0.0.12"], "node_mtu": 1500}, []),
    ({"ntp_servers": "ntp1.example.test"}, ["ntp_servers"]),
    ({"ntp_servers": ["ntp1.example.test iburst"]}, ["ntp_servers"]),
    ({"node_mtu": "9000"}, ["node_mtu"]),
    ({"node_mtu": 9216}, ["node_mtu"]),
])
def test_a_wrong_setting_stops_the_run_before_any_vm(profile, named):
    assert [problem.split()[0] for problem in node_setting_problems(profile)] == named
