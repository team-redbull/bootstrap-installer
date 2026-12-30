locals {
  ignition_encoded = "data:text/plain;charset=utf-8;base64,${base64encode(var.ignition)}"
}

data "ignition_file" "hostname" {
  for_each = var.hostnames_ip_addresses

  path = "/etc/hostname"
  mode = "420"

  content {
    content = element(split(".", each.key), 0)
  }
}

data "ignition_file" "static_ip" {
  for_each = var.hostnames_ip_addresses

  # A keyfile, never an ifcfg file: RHCOS 10 (OpenShift 5) ignores ifcfg, and RHCOS still
  # takes one as "the network is configured" and drops the network-kargs of main.tf.
  # 384 = 0600: NetworkManager refuses a keyfile others can read.
  path = "/etc/NetworkManager/system-connections/ens192.nmconnection"
  mode = "384"

  content {
    content = templatefile("${path.module}/ens192.nmconnection.tmpl", {
      dns_addresses  = var.dns_addresses
      machine_cidr   = var.machine_cidr
      ip_address     = each.value
      gateway        = var.gateway
      cluster_domain = var.cluster_domain
      base_domain    = var.base_domain
      mtu            = var.mtu
    })
  }
}

data "ignition_config" "ign" {
  for_each = var.hostnames_ip_addresses

  merge {
    source = local.ignition_encoded
  }

  files = [
    data.ignition_file.hostname[each.key].rendered,
    data.ignition_file.static_ip[each.key].rendered,
  ]
}