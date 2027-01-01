"""vm_network may be the end of a port group's name: the EPG, which is all the segment knows."""
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyVmomi import vim  # noqa: E402

from ocp_bootstrap import port_group  # noqa: E402

LOG = logging.getLogger("test")
PROFILE = {"vcenter": "vc1", "vcenter_user": "u", "vcenter_password": "p", "datacenter": "dc", "vsphere_dvs_name": "DVS-prod",
           "vsphere_insecure_skip_verify": True}
# Which port groups each switch of the datacenter has.
SWITCHES = {
    "DVS-prod": ["prod|ocp|EPG_105", "prod|ocp|EPG_1050", "prod|ocp|OLD-EPG_105", "prod|a|EPG_7", "dr|a|EPG_7", "VLAN9",
                 "prod%2focp%2fEPG_9", "prod|ocp|EPG_20"],
    "DVS-dr": ["dr|ocp|EPG_105", "EPG_20", "dr|ocp|EPG_30"],
}


@pytest.fixture
def vcenter(monkeypatch):
    """One datacenter with SWITCHES. `closed` counts the sessions given back."""
    state = SimpleNamespace(closed=0)
    groups = [{"name": name, "config.distributedVirtualSwitch": switch} for switch, names in SWITCHES.items() for name in names]
    objects = {vim.Datacenter: [{"object": "datacenter", "name": "dc"}],
               vim.DistributedVirtualSwitch: [{"object": name, "name": name} for name in SWITCHES],
               vim.dvs.DistributedVirtualPortgroup: groups}
    service = SimpleNamespace(RetrieveContent=lambda: SimpleNamespace(rootFolder="root"))
    monkeypatch.setattr(port_group, "SmartConnect", lambda **kwargs: service)
    monkeypatch.setattr(port_group, "Disconnect", lambda connected: setattr(state, "closed", state.closed + 1))
    monkeypatch.setattr(port_group, "_below", lambda content, root, kind, *properties: objects[kind])
    return state


def find(name: str, switch: str = "DVS-prod") -> str:
    return port_group.find_port_group({**PROFILE, "vsphere_dvs_name": switch, "vm_network": name}, LOG)


@pytest.mark.parametrize("wanted, found", [
    ("EPG_105", "prod|ocp|EPG_105"),                # not EPG_1050, nor OLD-EPG_105
    ("ocp|EPG_105", "prod|ocp|EPG_105"),
    ("prod|a|EPG_7", "prod|a|EPG_7"),               # the whole name, where its end alone is not enough
    ("VLAN9", "VLAN9"),
    ("EPG_9", "prod%2focp%2fEPG_9"),
    ("/dc/network/folder/EPG_5", "/dc/network/folder/EPG_5"),  # an inventory path is terraform's to find
])
def test_the_port_group_is_found_by_the_end_of_its_name(vcenter, wanted, found):
    assert find(wanted) == found
    assert vcenter.closed == 1


@pytest.mark.parametrize("switch, wanted, found", [
    ("DVS-prod", "EPG_105", "prod|ocp|EPG_105"),            # the other switch has dr|ocp|EPG_105
    ("DVS-dr", "EPG_105", "dr|ocp|EPG_105"),
    ("DVS-prod", "EPG_20", "prod|ocp|EPG_20"),              # the other switch has exactly EPG_20
    ("/dc/network/net/DVS-prod", "EPG_20", "prod|ocp|EPG_20"),  # terraform takes the switch's path too
])
def test_another_switch_does_not_count(vcenter, switch, wanted, found):
    """terraform looks on the site's switch only (vsphere/main.tf)."""
    assert find(wanted, switch) == found


@pytest.mark.parametrize("wanted, message", [
    ("EPG_7", r"2 port groups on DVS-prod end in 'EPG_7': dr\|a\|EPG_7, prod\|a\|EPG_7"),
    ("EPG_10", "none of the 8 port groups on DVS-prod"),
    ("PG_105", "none of the 8 port groups on DVS-prod"),
    ("EPG_30", "none of the 8 port groups on DVS-prod"),    # it is on the other switch
])
def test_none_or_several_stop_the_run(vcenter, wanted, message):
    with pytest.raises(port_group.PortGroupError, match=message):
        find(wanted)


@pytest.mark.parametrize("error", [vim.fault.InvalidLogin(msg="Login failure"), ConnectionRefusedError("refused"), TimeoutError("timed out")])
def test_a_vcenter_that_cannot_be_asked_leaves_the_name_to_terraform(vcenter, monkeypatch, caplog, error):
    """As before the search: a site that gives the whole name must not need it."""
    def refuse(**kwargs):
        raise error
    monkeypatch.setattr(port_group, "SmartConnect", refuse)
    assert find("EPG_105") == "EPG_105"
    assert "terraform looks for exactly 'EPG_105'" in caplog.text


def test_an_unknown_switch_leaves_the_name_to_terraform(vcenter, caplog):
    assert find("EPG_105", "DVS-typo") == "EPG_105"
    assert "no DistributedVirtualSwitch named 'DVS-typo'" in caplog.text
    assert vcenter.closed == 1
