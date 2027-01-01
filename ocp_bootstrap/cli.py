import argparse
import logging
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

import yaml

from .argocd import register_cluster_in_argocd
from .cni import CILIUM, CniError, check_cni, inject_cilium, inject_ovn, network_type
from .constants import DEFAULT_WORK_DIR, CLUSTERS_DIR, TERRAFORM_DIR
from .csr import approve_csrs
from .dns import drop_bootstrap_records, ingress_records
from .installer import create_ignition_configs, create_manifests, fetch_installer
from .manifests import inject_argocd_serviceaccount, inject_chrony_configs
from .network import allocate_vlan, calculate_ips
from .port_group import PortGroupError, find_port_group
from .release import Release, choose_release, select_vm_template, unmirrored_repos
from .renderer import build_template_context, render_templates
from .site import load_site_profile
from .terraform import run_terraform, run_terraform_destroy
from .utils import setup_logging, validate_prerequisites
from .validate_inputs import validate_inputs


@dataclass
class ClusterCtx:
    """All resolved state for a single cluster bootstrap run."""
    name: str
    site: str
    profile: Dict[str, Any]
    cluster_dir: Path
    install_dir: Path
    ignition_dir: Path
    tfstate_path: Path
    logger: logging.Logger
    cluster_cfg: Dict[str, Any] = field(default_factory=dict)
    site_mirrors: List[Dict[str, str]] = field(default_factory=list)
    release: Release | None = None
    install_bin: str = ""
    segment: str = ""
    vlan_id: str = "0"
    ip_info: Dict = field(default_factory=dict)
    template_ctx: Dict = field(default_factory=dict)
    template_outputs: Dict = field(default_factory=dict)

    @property
    def kubeconfig(self) -> Path:
        return self.cluster_dir / "auth" / "kubeconfig"

    @property
    def cluster_domain(self) -> str:
        return f"{self.name}.{self.profile['base_domain']}"

    @property
    def installer_dir(self) -> Path:
        """Where the openshift-install taken from the mirror is, until the ignition configs exist."""
        return self.cluster_dir / ".installer"

    @property
    def terraform_bin(self) -> str:
        return self.profile.get("terraform_bin", "terraform")

    @property
    def terraform_dir(self) -> str:
        return self.profile.get("terraform_dir", str(TERRAFORM_DIR))

    @property
    def plugin_dir(self) -> str | None:
        return self.profile.get("terraform_plugin_dir") or None


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Bootstrap OpenShift UPI on vSphere (disconnected)")
    p.add_argument("--config", required=True, help="Cluster YAML (config/clusters/<name>.yaml)")
    p.add_argument("--work-dir", default=str(DEFAULT_WORK_DIR), help=f"Output directory (default: {DEFAULT_WORK_DIR})")
    p.add_argument("--destroy", action="store_true", help="Destroy the cluster (terraform destroy)")
    p.add_argument("--skip-dns", action="store_true", help="No effect: this tool no longer creates *.apps")
    p.add_argument("--allow-replace", action="store_true",
                   help="Apply a terraform plan that deletes or replaces VMs (default: stop). Read the plan first")
    p.add_argument("--skip-terraform", action="store_true", help="Skip terraform (generate configs only)")
    p.add_argument("--skip-csr", action="store_true", help="Skip CSR approval loop")
    p.add_argument("--skip-ignition", action="store_true", help="Skip openshift-install (use existing ignition)")
    p.add_argument("--skip-argocd", action="store_true", help="Skip ArgoCD hub registration")
    p.add_argument("--csr-timeout", type=int, default=45, help="CSR approval timeout in minutes (default: 45)")
    return p.parse_args()


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

def _die(msg: str) -> None:
    print(f"ERROR: {msg}")
    sys.exit(1)


def _validate_name(name: str) -> None:
    if len(name) > 27:
        _die(f"Cluster name '{name}' exceeds 27 characters")
    if not all(c.isalnum() or c == "-" for c in name):
        _die(f"Cluster name '{name}': only alphanumeric + hyphens allowed")
    if name.startswith("-") or name.endswith("-"):
        _die(f"Cluster name '{name}': cannot start or end with a hyphen")


def _build_context(args) -> ClusterCtx:
    config_path = Path(args.config)
    if not config_path.exists():
        available = [f.stem for f in CLUSTERS_DIR.glob("*.yaml")] if CLUSTERS_DIR.exists() else []
        _die(f"Config not found: {config_path}" + (f"  Available: {available}" if available else ""))

    cluster_cfg = yaml.safe_load(config_path.read_text()) or {}
    name = cluster_cfg.get("cluster_name")
    site = cluster_cfg.get("site")
    if not name:
        _die("'cluster_name' is required in the cluster config")
    if not site:
        _die("'site' is required in the cluster config")
    _validate_name(name)

    cluster_dir = Path(args.work_dir) / name
    cluster_dir.mkdir(parents=True, exist_ok=True)
    logger = setup_logging(name, cluster_dir)

    profile = load_site_profile(site)
    site_mirrors = profile.get("image_mirrors") or []
    profile.update({k: v for k, v in cluster_cfg.items() if k not in ("cluster_name", "site")})
    try:
        network_type(profile)
    except CniError as e:
        _die(str(e))
    logger.info(f"=== Bootstrap: {name} | site: {site} | dir: {cluster_dir} ===")

    return ClusterCtx(
        name=name, site=site, profile=profile,
        cluster_dir=cluster_dir,
        install_dir=cluster_dir / "install",
        ignition_dir=cluster_dir / "ignition",
        tfstate_path=cluster_dir / "terraform.tfstate",
        logger=logger,
        cluster_cfg=cluster_cfg,
        site_mirrors=site_mirrors,
        segment=cluster_cfg.get("segment") or "",
        vlan_id=str(cluster_cfg.get("vlan_id", "0")),
    )


# ---------------------------------------------------------------------------
# Phases  (add a new phase: write _run_X, add one line to main)
# ---------------------------------------------------------------------------

def _run_destroy(ctx: ClusterCtx) -> None:
    tfvars = ctx.cluster_dir / "terraform.tfvars"
    if not tfvars.exists():
        ctx.logger.error(f"No terraform.tfvars at {tfvars}. Run bootstrap first.")
        sys.exit(1)
    run_terraform_destroy(terraform_bin=ctx.terraform_bin, terraform_dir=ctx.terraform_dir,
                          tfvars_path=tfvars, tfstate_path=ctx.tfstate_path,
                          plugin_dir=ctx.plugin_dir, logger=ctx.logger)


def _run_release(ctx: ClusterCtx) -> None:
    """Which release this run installs, and whether the config can install it."""
    try:
        ctx.release = choose_release(ctx.profile)
        select_vm_template(ctx.profile, ctx.cluster_cfg, ctx.release.minor)
        check_cni(ctx.profile, ctx.release)
    except RuntimeError as e:  # ReleaseError, CniError, or a binary that does not run
        ctx.logger.error(str(e))
        sys.exit(1)
    unmirrored = unmirrored_repos(ctx.release, ctx.profile.get("image_mirrors") or [])
    if unmirrored:
        ctx.logger.error(f"image_mirrors has no entry for {', '.join(unmirrored)}: OpenShift "
                         f"{ctx.release.version} pulls its images from there")
        sys.exit(1)
    ctx.logger.info(f"OpenShift {ctx.release.version} | CNI: {network_type(ctx.profile)} | "
                    f"VM template: {ctx.profile.get('vm_template')}")


def _run_installer(ctx: ClusterCtx, args) -> None:
    """openshift-install: the configured one, or the release's own, from the site's mirror.

    Never from the cluster's own image_mirrors: this run executes the binary next to the
    vCenter password, and a cluster config may come from a request (create-upi-cluster).
    """
    if args.skip_ignition:
        return
    ctx.install_bin = ctx.profile.get("openshift_install_bin") or ""
    if ctx.install_bin:
        return
    try:
        ctx.install_bin = fetch_installer(
            ctx.release, ctx.site_mirrors, ctx.installer_dir, ctx.logger)
    except RuntimeError as e:
        ctx.logger.error(str(e))
        sys.exit(1)


def _run_port_group(ctx: ClusterCtx) -> None:
    if not ctx.profile.get("vm_network"):
        return  # build_template_context says so
    try:
        ctx.profile["vm_network"] = find_port_group(ctx.profile, ctx.logger)
    except PortGroupError as e:
        ctx.logger.error(str(e))
        sys.exit(1)


def _run_network(ctx: ClusterCtx) -> None:
    if not ctx.segment:
        ctx.segment, ctx.vlan_id = allocate_vlan(
            cluster_name=ctx.name, site=ctx.site,
            vlan_manager_url=ctx.profile["vlan_manager_url"],
            vrf=ctx.profile.get("vlan_manager_vrf", "default"),
            logger=ctx.logger,
        )
    ctx.ip_info = calculate_ips(ctx.segment, ctx.profile, ctx.logger)


def _run_templates(ctx: ClusterCtx) -> None:
    ctx.template_ctx = build_template_context(
        cluster_name=ctx.name, profile=ctx.profile, ip_info=ctx.ip_info,
        segment=ctx.segment, vlan_id=ctx.vlan_id, cluster_dir=ctx.cluster_dir,
    )
    ctx.template_outputs = render_templates(ctx.template_ctx, ctx.cluster_dir, ctx.logger)


def _run_ignition(ctx: ClusterCtx, args) -> None:
    if args.skip_ignition:
        ctx.logger.info("Skipping ignition (--skip-ignition)")
        return
    create_manifests(ctx.install_bin, ctx.install_dir, ctx.logger)
    if network_type(ctx.profile) == CILIUM:
        inject_cilium(ctx.template_outputs["cni"], ctx.profile, ctx.release, ctx.install_dir, ctx.logger)
    else:
        inject_ovn(ctx.template_outputs["cni"], ctx.install_dir, ctx.logger)
    if "chrony" in ctx.template_outputs:
        inject_chrony_configs(ctx.template_outputs["chrony"], ctx.install_dir, ctx.logger)
    else:
        ctx.logger.warning("No ntp_servers in the site profile: the nodes keep RHCOS's time servers, which are on "
                           "the internet. In a disconnected site their clocks drift apart, and etcd and "
                           "certificates break")
    inject_argocd_serviceaccount(ctx.install_dir, ctx.logger)
    create_ignition_configs(ctx.install_bin, ctx.install_dir, ctx.ignition_dir, ctx.logger)
    shutil.rmtree(ctx.installer_dir, ignore_errors=True)  # 750 MB nothing needs any more


def _log_ingress_records(ctx: ClusterCtx) -> None:
    ctx.logger.info("This tool does not make the ingress DNS records, and the cluster does not become Available "
                    "without them (create-upi-cluster makes them; without it, make them now):\n"
                    + ingress_records(ctx.cluster_domain, ctx.ip_info["infra_ips"]))


def _run_csr(ctx: ClusterCtx, args) -> None:
    if args.skip_csr:
        ctx.logger.info("Skipping CSR approval (--skip-csr): api and api-int keep the bootstrap's address")
        return
    approve_csrs(ctx.kubeconfig, ctx.logger, timeout_minutes=args.csr_timeout)
    drop_bootstrap_records(ctx.cluster_domain, ctx.ip_info["bootstrap_ip"], ctx.kubeconfig, ctx.logger,
                           update_server=ctx.profile.get("dns_update_server") or "")


def _run_argocd(ctx: ClusterCtx, args) -> None:
    if args.skip_argocd or not ctx.profile.get("argocd_hub_api_url"):
        if args.skip_argocd:
            ctx.logger.info("Skipping ArgoCD registration (--skip-argocd)")
        return
    register_cluster_in_argocd(ctx.name, ctx.kubeconfig, ctx.profile, ctx.logger)


def _run_terraform(ctx: ClusterCtx, args) -> None:
    if args.skip_terraform:
        ctx.logger.info("Skipping terraform (--skip-terraform)")
        return
    run_terraform(terraform_bin=ctx.terraform_bin, terraform_dir=ctx.terraform_dir,
                  tfvars_path=ctx.template_outputs["terraform.tfvars"],
                  tfstate_path=ctx.tfstate_path, plugin_dir=ctx.plugin_dir, logger=ctx.logger,
                  allow_replace=args.allow_replace)
    _run_csr(ctx, args)
    _run_argocd(ctx, args)


def _save_context(ctx: ClusterCtx) -> None:
    ctx_file = ctx.cluster_dir / "cluster-context.yaml"
    dump = {k: v for k, v in ctx.template_ctx.items() if isinstance(v, (str, int, float, list, dict, bool))}
    ctx_file.write_text(yaml.dump(dump, default_flow_style=False))

    compute = ", ".join(ctx.ip_info.get("compute_ips", [])) or "(none)"
    ctx.logger.info(f"""
{'='*70}
  CLUSTER BOOTSTRAP COMPLETE: {ctx.name}
{'='*70}

  Site:          {ctx.profile.get('site_name', ctx.site)}
  Segment:       {ctx.segment}  (gateway: {ctx.ip_info.get('gateway', '')})
  Control Plane: {', '.join(ctx.ip_info.get('control_plane_ips', []))}
  Infra Nodes:   {', '.join(ctx.ip_info.get('infra_ips', []))}
  Compute Nodes: {compute}

  Kubeconfig:    {ctx.cluster_dir}/auth/kubeconfig
  Context file:  {ctx_file}

  export KUBECONFIG={ctx.cluster_dir}/auth/kubeconfig
{'='*70}""")


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

def main() -> None:
    args = parse_args()
    ctx = _build_context(args)
    validate_prerequisites(ctx.profile, args, ctx.logger)

    if args.destroy:
        _run_destroy(ctx)
        return

    _run_release(ctx)
    validate_inputs(ctx.profile, ctx.logger)
    _run_port_group(ctx)
    _run_installer(ctx, args)
    _run_network(ctx)
    _run_templates(ctx)
    _run_ignition(ctx, args)
    _log_ingress_records(ctx)
    _run_terraform(ctx, args)
    _save_context(ctx)
