"""The bootstrap's address leaves api and api-int, once its job is done, and never costs the run."""
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ocp_bootstrap import dns, site  # noqa: E402

LOG = logging.getLogger("test")
UPDATE = ("update delete api.c1.example.test A 10.0.5.7\n"
          "update delete api-int.c1.example.test A 10.0.5.7\n"
          "send\n")


@pytest.fixture
def commands(tmp_path, monkeypatch):
    """`oc` prints the next line of the file `status` (the last one again and again, an empty line is a failed
    call); `nsupdate` records what it was sent, and fails while the file `dns-down` exists."""
    (tmp_path / "oc").write_text(f"""#!/bin/sh
[ "$KUBECONFIG" = "{tmp_path}/kubeconfig" ] || exit 9
line=$(head -1 {tmp_path}/status)
[ "$(wc -l < {tmp_path}/status)" -le 1 ] || sed -i.bak 1d {tmp_path}/status
[ -n "$line" ] || exit 1
printf %s "$line"
""")
    (tmp_path / "nsupdate").write_text(f"#!/bin/sh\n[ ! -e {tmp_path}/dns-down ] || {{ echo REFUSED >&2; exit 2; }}\ncat >> {tmp_path}/sent\n")
    for name in ("oc", "nsupdate"):
        (tmp_path / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")
    monkeypatch.setattr(dns.time, "sleep", lambda seconds: None)
    return tmp_path


def drop(commands, **kwargs) -> bool:
    return dns.drop_bootstrap_records("c1.example.test", "10.0.5.7", commands / "kubeconfig", LOG, **kwargs)


def sent(commands) -> str:
    file = commands / "sent"
    return file.read_text() if file.exists() else ""


def test_the_bootstrap_is_removed_once_it_is_done(commands):
    """Not before: until then its address is what serves the API. A failed call is asked again."""
    (commands / "status").write_text("\nprogressing\ncomplete\n")
    assert drop(commands) is True
    assert sent(commands) == UPDATE


def test_the_sites_dns_server_gets_the_update(commands):
    (commands / "status").write_text("complete\n")
    assert drop(commands, update_server="10.0.0.10") is True
    assert sent(commands) == "server 10.0.0.10\n" + UPDATE


def test_a_bootstrap_that_is_not_done_keeps_its_address(commands, caplog):
    (commands / "status").write_text("progressing\n")
    assert drop(commands) is False
    assert sent(commands) == ""
    assert "does not say complete" in caplog.text


def test_a_dns_server_that_refuses_does_not_fail_the_run(commands, caplog):
    """The cluster is installed; the log has the command that is left to run."""
    (commands / "status").write_text("complete\n")
    (commands / "dns-down").touch()
    assert drop(commands) is False
    assert "REFUSED" in caplog.text
    assert "printf '" + UPDATE.replace("\n", "\\n") + "' | nsupdate -v" in caplog.text


def test_the_ingress_records_name_every_infra_node():
    assert [line.split() for line in dns.ingress_records("c1.example.test", ["10.0.5.1", "10.0.5.2"]).splitlines()] == [
        ["avi.c1.example.test", "A", "10.0.5.1"],
        ["avi.c1.example.test", "A", "10.0.5.2"],
        ["ingress.c1.example.test", "CNAME", "avi.c1.example.test"],
        ["*.apps.c1.example.test", "CNAME", "ingress.c1.example.test"],
    ]


def test_the_workers_api_tokens_are_not_asked_for(tmp_path, monkeypatch, capsys):
    """The site profile is shared with create-upi-cluster's worker, which calls those APIs. This tool does not."""
    (tmp_path / "s1.yaml").write_text("dns_api_token_env: DNS_API_TOKEN\nvcenter_password_env: NO_SUCH_VARIABLE\n")
    monkeypatch.setattr(site, "SITES_DIR", tmp_path)
    profile = site.load_site_profile("s1")
    printed = capsys.readouterr().out
    assert "NO_SUCH_VARIABLE" in printed and "DNS_API_TOKEN" not in printed
    assert "dns_api_token" not in profile
