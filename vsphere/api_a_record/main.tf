resource "null_resource" "a_record" {
  for_each = toset(var.ip_addresses)
  provisioner "local-exec" {
    command = "printf '%s\\n' ${var.update_server == "" ? "" : "'server ${var.update_server}' "}'update add api.${var.cluster_domain} 86400 IN A ${each.value}' 'update add api-int.${var.cluster_domain} 86400 IN A ${each.value}' send | nsupdate -v -d"
  }
}