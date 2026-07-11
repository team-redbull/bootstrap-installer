# Graph Report - .  (2026-07-11)

## Corpus Check
- Corpus is ~8,611 words - fits in a single context window. You may not need a graph.

## Summary
- 206 nodes · 416 edges · 18 communities (17 shown, 1 thin omitted)
- Extraction: 94% EXTRACTED · 6% INFERRED · 0% AMBIGUOUS · INFERRED: 24 edges (avg confidence: 0.82)
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- CLI Phase Orchestration
- CSR Approval & Terraform Runner
- EC2 Instance & Ignition Module
- AWS Root Module Wiring
- OpenShift Installer Wrapper
- IP Layout & Network Calculation
- Route53 DNS Records
- Bootstrap S3 & IAM
- ArgoCD Hub Registration
- Node FQDN Locals
- Bootstrap Module Inputs
- VPC Security Group
- Subnet & Routing
- Terraform Provider Lock

## God Nodes (most connected - your core abstractions)
1. `run_cmd()` - 17 edges
2. `ClusterCtx` - 15 edges
3. `module.bootstrap` - 14 edges
4. `var.cluster_id` - 14 edges
5. `aws_instance.node` - 12 edges
6. `module.control_plane` - 11 edges
7. `module.infra` - 11 edges
8. `module.compute` - 11 edges
9. `main()` - 11 edges
10. `aws_subnet.ocp` - 10 edges

## Surprising Connections (you probably didn't know these)
- `IP calculation from subnet offsets` --references--> `calculate_ips()`  [INFERRED]
  README.md → ocp_bootstrap/network.py
- `IP allocation offsets (defaults.yaml)` --shares_data_with--> `calculate_ips()`  [INFERRED]
  config/defaults.yaml → ocp_bootstrap/network.py
- `Example cluster config (segment)` --conceptually_related_to--> `Three-layer config merge`  [INFERRED]
  config/clusters/example-cluster.yaml → README.md
- `IP allocation offsets (defaults.yaml)` --conceptually_related_to--> `Three-layer config merge`  [INFERRED]
  config/defaults.yaml → README.md
- `AWS site profile (aws-site.yaml)` --conceptually_related_to--> `Three-layer config merge`  [INFERRED]
  config/sites/aws-site.yaml → README.md

## Import Cycles
- None detected.

## Hyperedges (group relationships)
- **End-to-end UPI provisioning flow** — readme_ip_calculation, readme_v4_internal_subnet, readme_bootstrap_ignition_s3, readme_csr_approval_loop, readme_argocd_hub_registration [INFERRED 0.85]
- **Three-layer config merge layers** — config_defaults_ip_offsets, config_sites_aws_site_aws_site_profile, config_clusters_example_cluster_cluster_config, readme_three_layer_config_merge [EXTRACTED 1.00]
- **Private cluster networking model** — readme_private_cluster, readme_private_route53_zone, readme_dns_round_robin, readme_nat_outbound [INFERRED 0.85]

## Communities (18 total, 1 thin omitted)

### Community 0 - "CLI Phase Orchestration"
Cohesion: 0.10
Nodes (27): Phase orchestration (_run_X functions), Namespace, _build_context(), ClusterCtx, _die(), main(), parse_args(), Path (+19 more)

### Community 1 - "CSR Approval & Terraform Runner"
Cohesion: 0.11
Nodes (26): CompletedProcess, approve_csrs(), Logger, Path, Poll and approve pending CSRs until the cluster is Available., _build_init_cmd(), Logger, Path (+18 more)

### Community 2 - "EC2 Instance & Ignition Module"
Cohesion: 0.19
Nodes (19): aws_instance.node, data.ignition_config.bootstrap, data.ignition_config.node, data.ignition_file.hostname, local.ignition_encoded, local.user_data, output.instance_ids, output.private_ips (+11 more)

### Community 3 - "AWS Root Module Wiring"
Cohesion: 0.19
Nodes (20): module.compute, module.control_plane, module.dns, module.infra, var.aws_region, var.base_domain, var.compute_disk_size, var.compute_ignition_path (+12 more)

### Community 4 - "OpenShift Installer Wrapper"
Cohesion: 0.15
Nodes (17): _run_ignition(), create_ignition_configs(), create_manifests(), inject_v4_internal_subnet(), Logger, Path, Inject v4InternalSubnet manifest into the openshift manifests directory., Run openshift-install create ignition-configs and copy outputs. (+9 more)

### Community 5 - "IP Layout & Network Calculation"
Cohesion: 0.15
Nodes (15): Example cluster config (segment), IP allocation offsets (defaults.yaml), AWS site profile (aws-site.yaml), IPv4Network, IPv6Network, _run_network(), calculate_ips(), Any (+7 more)

### Community 6 - "Route53 DNS Records"
Cohesion: 0.38
Nodes (10): aws_route53_record.api, aws_route53_record.api_int, aws_route53_record.apps, aws_route53_record.node, var.api_ips, var.apps_ips, var.cluster_domain, var.node_records (+2 more)

### Community 7 - "Bootstrap S3 & IAM"
Cohesion: 0.40
Nodes (10): aws_iam_instance_profile.bootstrap, aws_iam_role.bootstrap, aws_iam_role_policy.bootstrap_s3, aws_s3_bucket.bootstrap, data.aws_caller_identity.current, local.bootstrap_fqdn, local.bootstrap_s3, local.bucket_name (+2 more)

### Community 8 - "ArgoCD Hub Registration"
Cohesion: 0.27
Nodes (10): _apply_to_spoke(), Logger, Path, Write a manifest to a tempfile and apply it to the spoke cluster., Poll the argocd-manager-token Secret until the token controller populates it., Register the spoke cluster in ArgoCD on the hub cluster.      Creates an argocd-, register_cluster_in_argocd(), _wait_for_sa_token() (+2 more)

### Community 9 - "Node FQDN Locals"
Cohesion: 0.29
Nodes (7): local.compute_fqdns, local.control_plane_fqdns, local.infra_fqdns, var.cluster_domain, var.compute_count, var.control_plane_count, var.infra_count

### Community 10 - "Bootstrap Module Inputs"
Cohesion: 0.40
Nodes (6): aws_s3_object.bootstrap, module.bootstrap, var.bootstrap_disk_size, var.bootstrap_ignition_path, var.bootstrap_instance_type, var.bootstrap_ip

### Community 11 - "VPC Security Group"
Cohesion: 0.40
Nodes (5): aws_route53_zone.private, aws_security_group.ocp, data.aws_vpc.this, var.allowed_cidrs, var.vpc_id

### Community 12 - "Subnet & Routing"
Cohesion: 0.40
Nodes (5): aws_route_table_association.ocp, aws_subnet.ocp, var.availability_zone, var.route_table_id, var.subnet_cidr

## Knowledge Gaps
- **10 isolated node(s):** `provider.registry.terraform.io/community-terraform-providers/ignition`, `provider.registry.terraform.io/hashicorp/aws`, `var.base_domain`, `ArgoCD hub cluster registration`, `CSR auto-approval loop` (+5 more)
  These have ≤1 connection - possible missing edges or undocumented components.
- **1 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `calculate_ips()` connect `IP Layout & Network Calculation` to `CLI Phase Orchestration`?**
  _High betweenness centrality (0.039) - this node is a cross-community bridge._
- **Why does `run_cmd()` connect `CSR Approval & Terraform Runner` to `ArgoCD Hub Registration`, `OpenShift Installer Wrapper`?**
  _High betweenness centrality (0.036) - this node is a cross-community bridge._
- **Why does `ClusterCtx` connect `CLI Phase Orchestration` to `ArgoCD Hub Registration`, `OpenShift Installer Wrapper`, `IP Layout & Network Calculation`?**
  _High betweenness centrality (0.026) - this node is a cross-community bridge._
- **What connects `provider.registry.terraform.io/community-terraform-providers/ignition`, `provider.registry.terraform.io/hashicorp/aws`, `var.base_domain` to the rest of the system?**
  _32 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `CLI Phase Orchestration` be split into smaller, more focused modules?**
  _Cohesion score 0.1 - nodes in this community are weakly interconnected._
- **Should `CSR Approval & Terraform Runner` be split into smaller, more focused modules?**
  _Cohesion score 0.11330049261083744 - nodes in this community are weakly interconnected._