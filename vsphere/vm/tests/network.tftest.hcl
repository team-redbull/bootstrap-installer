# The network of a VM, planned against a mock vCenter (`terraform init && terraform test` here).

mock_provider "vsphere" {}

variables {
  hostnames_ip_addresses = { "c1-infra-01.c1.example.test" = "10.0.5.1" }
  ignition               = "{\"ignition\":{\"version\":\"3.2.0\"}}"
  disk_thin_provisioned  = true
  disk_size              = 120
  template_uuid          = "t"
  guest_id               = "coreos64Guest"
  resource_pool_id       = "r"
  folder_id              = "f"
  datastore_cluster_id   = "d"
  network_id             = "n"
  datacenter_id          = "dc"
  cluster_domain         = "c1.example.test"
  base_domain            = "example.test"
  machine_cidr           = "10.0.5.0/24"
  gateway                = "10.0.5.254"
  memory                 = 8192
  num_cpus               = 4
  mtu                    = 9000
  dns_addresses          = ["10.0.0.10", "10.0.0.11"]
}

run "one_networkmanager_keyfile_and_no_ifcfg" {
  command = plan

  assert {
    condition = toset([for f in jsondecode(data.ignition_config.ign["c1-infra-01.c1.example.test"].rendered).storage.files : "${f.path} ${f.mode}"]) == toset([
      "/etc/hostname 420",
      "/etc/NetworkManager/system-connections/ens192.nmconnection 384", # 0600, or NetworkManager refuses it
    ])
    error_message = "RHCOS 10 ignores ifcfg files, and one there makes RHCOS drop the network-kargs"
  }

  assert {
    condition     = data.ignition_file.static_ip["c1-infra-01.c1.example.test"].content[0].content == <<-EOT
      [connection]
      id=ens192
      type=ethernet
      interface-name=ens192
      autoconnect=true

      [ethernet]
      mtu=9000

      [ipv4]
      method=manual
      address1=10.0.5.1/24,10.0.5.254
      dns=10.0.0.10;10.0.0.11;
      dns-search=c1.example.test;example.test;

      [ipv6]
      method=disabled
    EOT
    error_message = data.ignition_file.static_ip["c1-infra-01.c1.example.test"].content[0].content
  }

  assert {
    condition     = vsphere_virtual_machine.vm["c1-infra-01.c1.example.test"].extra_config["guestinfo.afterburn.initrd.network-kargs"] == "ip=10.0.5.1::10.0.5.254:255.255.255.0:c1-infra-01:ens192:none:10.0.0.10"
    error_message = "the network-kargs changed"
  }
}
