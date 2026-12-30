variable "hostnames_ip_addresses" {
  type = map(string)
}

variable "cluster_domain" {
  type = string
}

variable "update_server" {
  type        = string
  default     = ""
  description = "The DNS server nsupdate sends to; empty: the one the resolver's SOA record names."
}
