"""vm_network may be the end of a port group's name: the EPG, which is all the segment knows."""
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ocp_bootstrap import port_group, vsphere_check  # noqa: E402

LOG = logging.getLogger("test")
PROFILE = {"vcenter": "vc1", "vcenter_user": "u", "vcenter_password": "p", "datacenter": "dc", "vsphere_insecure_skip_verify": True}
NETWORKS = ["VM Network", "prod|ocp|EPG_105", "prod|ocp|EPG_1050", "prod|ocp|OLD-EPG_105", "prod|a|EPG_7", "dr|a|EPG_7", "prod%2focp%2fEPG_9"]


class Answer:
    def __init__(self, value, status=200):
        self.value, self.status = value, status

    def raise_for_status(self):
        if self.status >= 400:
            raise vsphere_check.requests.HTTPError(f"{self.status} from vCenter")

    def json(self):
        return {"value": self.value}


@pytest.fixture
def vcenter(monkeypatch):
    """vCenter's answers by the end of the path before `?`; what was asked is under `asked`."""
    answers = {"session": Answer("s1"), "datacenter": Answer([{"datacenter": "datacenter-3"}]),
               "network": Answer([{"name": name} for name in NETWORKS]), "asked": []}

    def request(url, **kwargs):
        answers["asked"].append(url)
        return answers[url.partition("?")[0].rpartition("/")[2]]
    monkeypatch.setattr(vsphere_check.requests, "post", request)
    monkeypatch.setattr(vsphere_check.requests, "get", request)
    return answers


def find(name: str) -> str:
    return port_group.find_port_group({**PROFILE, "vm_network": name}, LOG)


@pytest.mark.parametrize("wanted, found", [
    ("EPG_105", "prod|ocp|EPG_105"),                # not EPG_1050, nor OLD-EPG_105
    ("ocp|EPG_105", "prod|ocp|EPG_105"),
    ("prod|a|EPG_7", "prod|a|EPG_7"),
    ("VM Network", "VM Network"),
    ("EPG_9", "prod%2focp%2fEPG_9"),
    ("/dc/network/folder/EPG_5", "/dc/network/folder/EPG_5"),  # an inventory path is terraform's to find
])
def test_the_port_group_is_found_by_the_end_of_its_name(vcenter, wanted, found):
    assert find(wanted) == found
    assert vcenter["asked"][-1].endswith("/network?filter.types=DISTRIBUTED_PORTGROUP&filter.datacenters=datacenter-3")


@pytest.mark.parametrize("wanted, message", [
    ("EPG_7", r"2 port groups in dc end in 'EPG_7': dr\|a\|EPG_7, prod\|a\|EPG_7"),
    ("EPG_10", "none of the 7 port groups"),
    ("PG_105", "none of the 7 port groups"),
])
def test_none_or_several_stop_the_run(vcenter, wanted, message):
    with pytest.raises(port_group.PortGroupError, match=message):
        find(wanted)


@pytest.mark.parametrize("asked, answer", [
    ("session", Answer(None, 401)), ("network", Answer(None, 500)), ("datacenter", Answer([]))])
def test_a_vcenter_that_cannot_be_asked_leaves_the_name_to_terraform(vcenter, caplog, asked, answer):
    """As before the search: a site that gives the whole name must not need it."""
    vcenter[asked] = answer
    assert find("EPG_105") == "EPG_105"
    assert "terraform looks for exactly 'EPG_105'" in caplog.text
