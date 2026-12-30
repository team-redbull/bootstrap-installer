import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from jinja2 import Environment, FileSystemLoader

from .cni import CILIUM, network_type
from .constants import PULL_SECRET_FILE, SSH_PUBLIC_KEY_FILE, TEMPLATES_DIR, TRUST_BUNDLE_FILE


def build_template_context(
    cluster_name: str,
    profile: Dict[str, Any],
    ip_info: Dict[str, Any],
    segment: str,
    vlan_id: str,
    cluster_dir: Path,
) -> Dict[str, Any]:
    """Merge all data into a single Jinja2 template context."""

    # Required inputs live at fixed paths under config/ (see docs/CONFIGURATION.md).
    # validate_inputs() already checked these exist before this phase runs —
    # read unconditionally here so a bug in that gate surfaces immediately.
    pull_secret = PULL_SECRET_FILE.read_text().strip()
    ssh_key = SSH_PUBLIC_KEY_FILE.read_text().strip()

    # Optional: only needed if the mirror registry uses a self-signed/internal CA.
    additional_trust_bundle = ""
    if TRUST_BUNDLE_FILE.exists():
        additional_trust_bundle = TRUST_BUNDLE_FILE.read_text().strip()

    vm_network = profile.get("vm_network")
    if not vm_network:
        raise ValueError(
            "vm_network is required in the cluster config "
            "(e.g. vm_network: VLAN105-OCP)"
        )

    return {
        "cluster_name": cluster_name,
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        **profile,
        **ip_info,
        "segment": segment,
        "vlan_id": vlan_id,
        "vm_network": vm_network,
        "ignition_dir": str(cluster_dir / "ignition"),
        "pull_secret": pull_secret,
        "ssh_key": ssh_key,
        "additional_trust_bundle": additional_trust_bundle,
        "vcenter_password": profile.get("vcenter_password", ""),
        "network_type": network_type(profile),
        "node_mtu": profile.get("node_mtu", 9000),
        # Networking defaults — override in site profile if needed
        "cluster_network_cidr": profile.get("cluster_network_cidr", "10.132.0.0/14"),
        "cluster_network_host_prefix": profile.get("cluster_network_host_prefix", 23),
        "service_network_cidr": profile.get("service_network_cidr", "172.31.0.0/16"),
    }


def render_templates(
    ctx: Dict[str, Any],
    cluster_dir: Path,
    logger: logging.Logger,
) -> Dict[str, Path]:
    """Render all Jinja2 templates and write output files."""
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        keep_trailing_newline=True,
    )
    outputs = {}

    # install-config.yaml
    install_config_dir = cluster_dir / "install"
    install_config_dir.mkdir(parents=True, exist_ok=True)
    out_path = install_config_dir / "install-config.yaml"
    out_path.write_text(env.get_template("install-config.yaml.j2").render(ctx))
    outputs["install-config"] = out_path
    logger.info(f"Rendered install-config.yaml -> {out_path}")

    backup = cluster_dir / "install-config.yaml.backup"
    shutil.copy2(out_path, backup)
    logger.debug(f"Backup install-config -> {backup}")

    # terraform.tfvars
    out_path = cluster_dir / "terraform.tfvars"
    out_path.write_text(env.get_template("terraform.tfvars.j2").render(ctx))
    outputs["terraform.tfvars"] = out_path
    logger.info(f"Rendered terraform.tfvars -> {out_path}")

    # The network plugin's input (injected after create manifests)
    name = "cilium-values.yaml" if ctx["network_type"] == CILIUM else "ovn-mtu-configuration.yaml"
    out_path = cluster_dir / name
    out_path.write_text(env.get_template(f"{name}.j2").render(ctx))
    outputs["cni"] = out_path
    logger.info(f"Rendered {name} -> {out_path}")

    if ctx.get("ntp_servers"):
        out_path = cluster_dir / "chrony.conf"
        out_path.write_text(env.get_template("chrony.conf.j2").render(ctx))
        outputs["chrony"] = out_path
        logger.info(f"Rendered chrony.conf -> {out_path}")

    return outputs
