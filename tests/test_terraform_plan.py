"""A plan that deletes or replaces a VM is not applied unless a person asked for that."""
import io
import json
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ocp_bootstrap import terraform  # noqa: E402

LOG = logging.getLogger("test")
VM = 'module.control_plane_vm[0].vsphere_virtual_machine.vm["c1-control-plane-01.c1.example.test"]'
PTR = 'module.mgmt_dns_a_records.null_resource.ptr_records["c1-control-plane-01.c1.example.test"]'
PASSWORD = "plan-holds-this-password"


def change(address: str, *actions: str, reason: str = "") -> dict:
    """As `terraform show -json` writes one."""
    found = {"address": address, "mode": "managed", "type": address.partition('["')[0].split(".")[-2], "change": {"actions": list(actions)}}
    return {**found, "action_reason": reason} if reason else found


def plan(*changes: dict, **more) -> str:
    return json.dumps({"format_version": "1.2", "variables": {"vsphere_password": {"value": PASSWORD}},
                       "resource_changes": list(changes), **more})


TAINTED_VM = change(VM, "delete", "create", reason="replace_because_tainted")
TAINTED_PTR = change(PTR, "delete", "create", reason="replace_because_tainted")


@pytest.fixture
def run(tmp_path, monkeypatch):
    """run_terraform with "yes" on stdin, as the install Job gives it. Returns what terraform was asked to do."""
    code = tmp_path / "vsphere"
    code.mkdir()
    (tmp_path / "terraform.tfvars").write_text("")
    binary = tmp_path / "terraform"
    binary.write_text(f'#!/bin/sh\necho "$1" >> {tmp_path}/calls\n[ "$1" != show ] || {{ cat {tmp_path}/plan.json; exit $(cat {tmp_path}/show-exit); }}\n')
    binary.chmod(0o755)

    def go(plan_json: str, show_exit: int = 0, **kwargs) -> list[str]:
        (tmp_path / "plan.json").write_text(plan_json)
        (tmp_path / "show-exit").write_text(str(show_exit))
        monkeypatch.setattr("sys.stdin", io.StringIO("yes\n"))
        try:
            terraform.run_terraform(str(binary), str(code), tmp_path / "terraform.tfvars", tmp_path / "c1.tfstate", LOG, **kwargs)
        except SystemExit as stop:
            assert stop.code == 1
        return (tmp_path / "calls").read_text().split()
    return go


@pytest.mark.parametrize("changes", [
    [],
    [change(VM, "create"), change(PTR, "create")],
    [change(VM, "no-op"), TAINTED_PTR],             # the DNS server refused the record: it is sent again
    [change(VM, "update"), change(PTR, "no-op")],   # a corrected port group
])
def test_what_is_missing_or_corrected_is_applied(run, changes):
    assert run(plan(*changes)) == ["init", "plan", "show", "apply"]


@pytest.mark.parametrize("changes", [
    [TAINTED_VM, change(PTR, "no-op")],                                          # the same configuration as before
    [change(VM, "create", "delete", reason="replace_because_cannot_update")],    # the other order
    [change(VM, "delete", reason="delete_because_each_key")],
    [change(VM, "forget")],                                                      # an action nobody weighed yet
    [change("vsphere_folder.folder", "delete", "create"), TAINTED_PTR],
])
def test_a_plan_that_deletes_is_refused_and_not_applied(run, caplog, changes):
    assert run(plan(*changes)) == ["init", "plan", "show"]
    assert "PLAN REFUSED" in caplog.text and changes[0]["address"] in caplog.text and "--allow-replace" in caplog.text
    assert PTR not in caplog.text and PASSWORD not in caplog.text


@pytest.mark.parametrize("plan_json, show_exit", [
    (f'{{"format_version": "1.2", "variables": "{PASSWORD}', 0), ("", 0), ("[]", 0), ("{}", 0), (plan(errored=True), 0),
    (plan({"address": VM, "type": "vsphere_virtual_machine"}), 0), (plan(change(VM, "create")), 1),
])
def test_a_plan_that_cannot_be_read_is_refused(run, caplog, plan_json, show_exit):
    assert run(plan_json, show_exit, allow_replace=True) == ["init", "plan", "show"]
    assert "PLAN REFUSED" in caplog.text and PASSWORD not in caplog.text


def test_a_person_can_allow_it(run, caplog):
    assert run(plan(TAINTED_VM), allow_replace=True) == ["init", "plan", "show", "apply"]
    assert f"--allow-replace: terraform deletes or replaces {VM}" in caplog.text
