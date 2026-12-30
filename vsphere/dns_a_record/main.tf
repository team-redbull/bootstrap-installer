resource "null_resource" "a_record" {
  for_each = var.hostnames_ip_addresses

  provisioner "local-exec" {
    command = "printf '%s\\n' ${var.update_server == "" ? "" : "'server ${var.update_server}' "}'update add ${element(split(".", each.key), 0)}.${var.cluster_domain} 86400 IN A ${each.value}' send | nsupdate -v -d"
  }
}

resource "null_resource" "ptr_records" {
  for_each = var.hostnames_ip_addresses
  provisioner "local-exec" {
    command = "printf '%s\\n' ${var.update_server == "" ? "" : "'server ${var.update_server}' "}'update add ${join(".", reverse(split(".", each.value)))}.in-addr.arpa. 86400 PTR ${element(split(".", each.key), 0)}.${var.cluster_domain}.' send | nsupdate -v -d"
  }
}