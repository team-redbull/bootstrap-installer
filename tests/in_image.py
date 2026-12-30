"""Runs INSIDE the built image, without a network (.github/workflows/image.yml, "Test the image").

Every openshift-install in /installers (scripts/fetch_binaries.sh), with OVN-Kubernetes and
with Cilium, up to the ignition configs a VM would boot; then the parts of the terraform code
that need no vCenter: the VM's network file and the DNS records. The image holds no installer:
a run takes it from the site's mirror, which CI does not have (tests/test_release_and_cni.py).
"""
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path

import yaml

APP = Path("/app")
INSTALLERS = Path("/installers")
MIRROR = "mirror.example.test:5000"
RELEASE_DEV = "quay.io/openshift-release-dev"
SITE = {
    "site_name": "ci", "vcenter": "vcenter.example.test", "vcenter_user": "ci", "datacenter": "dc",
    "vsphere_cluster": "c", "vsphere_datastore_cluster": "d", "vsphere_dvs_name": "s", "vsphere_folder": "/f",
    "base_domain": "example.test", "dns_servers": ["10.0.0.10", "10.0.0.11"],
    "cilium_image_registry": MIRROR, "ntp_servers": ["ntp1.example.test", "ntp2.example.test"],
    "image_mirrors": [{"source": f"{RELEASE_DEV}/{repo}", "mirror": f"{MIRROR}/ocp"}
                      for repo in ("ocp-release", "ocp-v4.0-art-dev", "ocp-v5.0-art-dev")],
}


def run(*cmd, **kwargs) -> str:
    result = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kwargs)
    if result.returncode:
        sys.exit(f"FAILED ({result.returncode}): {' '.join(map(str, cmd))}\n{result.stdout[-6000:]}\n{result.stderr[-6000:]}")
    return result.stdout


def files_of(ignition: Path) -> dict[str, str]:
    """path -> content of every file in an ignition config."""
    found = {}
    for entry in json.loads(ignition.read_text())["storage"]["files"]:
        header, _, data = (entry.get("contents") or {}).get("source", "").partition(",")
        raw = base64.b64decode(data) if header.endswith(";base64") else urllib.parse.unquote_to_bytes(data)
        found[entry["path"]] = raw.decode(errors="replace")
    return found


def check_install(minor: str, cni: str, work: Path) -> str:
    name = f"t{minor.replace('.', '')}-{cni[:3].lower()}"
    config = work / f"{name}.yaml"
    config.write_text(yaml.safe_dump({
        "cluster_name": name, "site": "ci", "segment": "10.0.5.0/24", "vm_network": "VLAN105",
        "openshift_version": minor, "openshift_install_bin": str(INSTALLERS / f"openshift-install-{minor}"),
        "cni": cni, "vm_template": f"rhcos-{minor}",
    }))
    run("python3", "bootstrap.py", "--config", config, "--work-dir", work, "--skip-terraform", cwd=APP)

    out = work / name
    for role in ("bootstrap", "master", "worker"):
        assert (out / "ignition" / f"{role}.ign").stat().st_size, role
    assert (out / "auth" / "kubeconfig").exists()
    files = files_of(out / "ignition" / "bootstrap.ign")
    manifests = {Path(p).name: text for p, text in files.items() if p.startswith("/opt/openshift/manifests/")}

    assert yaml.safe_load(manifests["cluster-network-02-config.yml"])["spec"]["networkType"] == cni
    operator = yaml.safe_load(manifests["cluster-network-03-config.yml"])["spec"]
    cilium = [yaml.safe_load(text) for file, text in sorted(manifests.items()) if "-06-cilium-" in file]
    if cni == "Cilium":
        assert operator == {"deployKubeProxy": False}
        kinds = {(o["kind"], o["metadata"]["name"]) for o in cilium}
        assert {("DaemonSet", "cilium"), ("DaemonSet", "cilium-envoy"), ("Deployment", "cilium-operator")} <= kinds
        settings = next(o["data"] for o in cilium if (o["kind"], o["metadata"]["name"]) == ("ConfigMap", "cilium-config"))
        assert settings["cluster-pool-ipv4-cidr"] == "10.132.0.0/14"  # install-config's clusterNetwork
        assert settings["kube-proxy-replacement"] == "true"
        assert settings["tunnel-port"] == "8223"
        assert settings["mtu"] == "9000"
        agent = next(o for o in cilium if (o["kind"], o["metadata"]["name"]) == ("DaemonSet", "cilium"))
        env = {e["name"]: e.get("value") for e in agent["spec"]["template"]["spec"]["containers"][0]["env"]}
        assert env["KUBERNETES_SERVICE_HOST"] == f"api-int.{name}.example.test"
        log = (out / f"{name}-bootstrap.log").read_text()
        assert "PRIVATE KEY" not in log and not re.search(r"tls\.key: \S", log)
    else:
        assert operator["defaultNetwork"]["ovnKubernetesConfig"] == {"mtu": 8900, "v4InternalSubnet": "100.65.0.0/16"}
        assert cilium == []

    # The clocks: in the folder the bootstrap renders the first MachineConfigs from.
    assert "openshift/* /etc/mcc/bootstrap" in files["/usr/local/bin/bootkube.sh"]
    for role in ("master", "worker"):
        chrony = yaml.safe_load(files[f"/opt/openshift/openshift/99-{role}-chrony.yaml"])
        source = chrony["spec"]["config"]["storage"]["files"][0]["contents"]["source"]
        assert b"server ntp2.example.test iburst\n" in base64.b64decode(source.partition("base64,")[2])
    argocd = [yaml.safe_load(text)["kind"] for file, text in sorted(manifests.items()) if "cluster-argocd-" in file]
    assert argocd == ["ServiceAccount", "Secret", "ClusterRoleBinding"]

    # The bootstrap node can pull the release: its own repository is mirrored.
    release_image = re.search(rf"{RELEASE_DEV}/ocp-release@sha256:[0-9a-f]{{64}}", "\n".join(files.values()))
    assert release_image, "no release image in bootstrap.ign"
    assert f"{RELEASE_DEV}/ocp-v{minor[0]}.0-art-dev" in files["/etc/containers/registries.conf"]
    return f"{name}: {len(manifests)} manifests, {len(cilium)} of them Cilium's"


def check_terraform(work: Path) -> None:
    code = work / "vsphere"
    run("cp", "-r", APP / "vsphere", code)
    rc = work / "providers.tfrc"
    rc.write_text(f'provider_installation {{\n  filesystem_mirror {{\n    path = "{code}/providers"\n  }}\n}}\n')
    env = {**os.environ, "TF_CLI_CONFIG_FILE": str(rc)}
    run("terraform", "init", "-input=false", cwd=code, env=env)
    run("terraform", "validate", cwd=code, env=env)

    # The VM's network file, planned with a mock vCenter (vsphere/vm/tests/).
    run("terraform", "init", "-input=false", cwd=code / "vm", env=env)
    run("terraform", "test", cwd=code / "vm", env=env)

    # The DNS records: what reaches nsupdate, and that the image has the real one.
    assert "nsupdate" in run("sh", "-c", "command -v nsupdate")
    fake = work / "fake"
    fake.mkdir()
    (fake / "nsupdate").write_text(f"#!/bin/sh\n{{ cat; echo ---; }} > {work}/dns.$$\n")
    (fake / "nsupdate").chmod(0o755)
    env["PATH"] = f"{fake}:{env['PATH']}"
    modules = {
        "api_a_record": {"ip_addresses": ["10.0.5.4"], "cluster_domain": "c1.example.test"},
        "dns_a_record": {"hostnames_ip_addresses": {"c1-infra-01.c1.example.test": "10.0.5.1"},
                         "cluster_domain": "c1.example.test"},
    }
    updates = [
        "update add api.c1.example.test 86400 IN A 10.0.5.4\nupdate add api-int.c1.example.test 86400 IN A 10.0.5.4\nsend\n",
        "update add c1-infra-01.c1.example.test 86400 IN A 10.0.5.1\nsend\n",
        "update add 1.5.0.10.in-addr.arpa. 86400 PTR c1-infra-01.c1.example.test.\nsend\n",
    ]
    for server, first in {"": "", "10.0.0.10": "server 10.0.0.10\n"}.items():
        for module, variables in modules.items():
            (code / module / "ci.auto.tfvars.json").write_text(json.dumps({**variables, "update_server": server}))
            run("terraform", "init", "-input=false", cwd=code / module, env=env)
            run("terraform", "apply", "-auto-approve", "-input=false", f"-state={work}/{module}{server}.tfstate",
                cwd=code / module, env=env)
        sent = sorted(file.read_text().removesuffix("---\n") for file in work.glob("dns.*"))
        assert sent == sorted(first + update for update in updates), sent
        for file in work.glob("dns.*"):
            file.unlink()


def main() -> None:
    auth = base64.b64encode(b"ci:ci").decode()
    (APP / "config/pull-secret.json").write_text(json.dumps({"auths": {MIRROR: {"auth": auth}}}))
    (APP / "config/ssh-public-key.pub").write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA ci\n")
    (APP / "config/sites/ci.yaml").write_text(yaml.safe_dump(SITE))
    minors = sorted(p.name.removeprefix("openshift-install-") for p in INSTALLERS.glob("openshift-install-*"))
    assert minors, "no openshift-install in /installers"
    assert not list(Path("/opt/ocp-bin").glob("openshift-install*")), "the image carries an openshift-install"
    print("oc", json.loads(run("oc", "version", "--client", "-o", "json"))["releaseClientVersion"])
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for minor in minors:
            for cni in ("OVNKubernetes", "Cilium"):
                print("ok", check_install(minor, cni, work), flush=True)
        check_terraform(work)
        print("ok terraform: the VM's network file and the DNS records")


if __name__ == "__main__":
    main()
