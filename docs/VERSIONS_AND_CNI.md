# OpenShift versions and network plugins

One image installs OpenShift 4.20, 4.22 and 5.0, each with OVN-Kubernetes or with
open-source Cilium. Both are chosen in the site profile or the cluster config:

```yaml
openshift_version: "5.0"      # or exactly, "5.0.7". IN QUOTES (YAML reads 4.20 as 4.2); default "4.20"
cni: Cilium                   # default OVNKubernetes
cilium_image_registry: mirror.registry.example.local:5000   # only for Cilium
```

A config that sets none of these installs what it did before: 4.20 with OVN-Kubernetes.

## Versions

| `openshift_version` | Release it installs | Nodes run | Images come from |
|---|---|---|---|
| `"4.20"` | 4.20.51 | RHCOS 9 | `quay.io/openshift-release-dev/ocp-v4.0-art-dev` |
| `"4.22"` | 4.22.27 | RHCOS 9 | `quay.io/openshift-release-dev/ocp-v4.0-art-dev` |
| `"5.0"` | 5.0.6 | RHCOS 10 | `quay.io/openshift-release-dev/ocp-v5.0-art-dev` |

CI tests these releases. **Any other release of them, such as 4.22.30, installs with the same
image:** mirror it, and name it exactly, `openshift_version: "4.22.30"`. The run logs the release
it installs. **A disconnected site should always name it exactly:** `"4.22"` alone means the release
in this table, not whichever 4.22 the mirror has, and a newer image may mean a newer one by it.

### Where openshift-install comes from

**From your mirror.** `openshift-install` installs exactly the release it was built from, and every
release holds its own, in its `installer` image. The run takes it from there with `oc` (about
500 MB) and deletes it once the ignition configs exist. It needs nothing new in the config:

- the registry and path: the **site profile's** `image_mirrors` entry for
  `quay.io/openshift-release-dev/ocp-release`. One in the cluster config is not used for this: the run
  executes the binary next to the vCenter password, and a cluster config can come from a request.
  The release must be there under the tag `<version>-x86_64`, as `oc adm release mirror` and
  `oc-mirror` write it;
- the login: `config/pull-secret.json`;
- the registry's CA, if it is a private one: `config/additional-trust-bundle.pem`.

The container must reach that registry, and the work directory needs 1 GB free. A release that is
not in the mirror stops the run before it creates anything.

To use a binary of your own instead, set `openshift_install_bin` to its path. **A config that still
names one from an older image (`openshift-install-4.20`) must drop that line**: the image no longer
has it, and the run stops and says so.

### Before the first install of a version

1. **Mirror that exact release**, with its signatures. From 4.21 on, nodes refuse release
   images whose sigstore signature is not in the mirror ("A signature was required"):
   `oc-mirror` v2 copies the signatures; with `oc adm release mirror` or `oc image mirror`,
   copy the `sha256-<digest>.sig` tags too. Mirror the release and its images **in one pass**:
   a tag pushed again later can point at another build than the images beside it, and a
   component is then missing. To check, both of these must answer:

   ```bash
   oc adm release info <mirror>/<path>:4.22.30-x86_64
   oc image info "$(oc adm release info --image-for=installer <mirror>/<path>:4.22.30-x86_64 | sed 's#.*@#<mirror>/<path>@#')"
   ```
2. **`image_mirrors`** must cover the version's source in the table. `config/defaults.yaml`
   has all of them, but a site or cluster that sets its own `image_mirrors` replaces the
   whole list: add `ocp-v5.0-art-dev` there. A run without it stops before it creates anything.
3. **Import the version's RHCOS OVA** into vCenter as a template, and name it in the site profile:

   ```yaml
   vm_templates:
     "4.22": rhcos-422
     "5.0": rhcos-500
   ```

   A version missing from `vm_templates` stops the run. One `vm_template: <name>` still
   works, for every version; a cluster's own `vm_template` always wins.
4. **OpenShift 5 only: the CPUs.** RHEL 10 needs x86-64-v3 (Intel Haswell or newer). The
   EVC mode of the vSphere cluster must not hide it.

## Cilium

Cilium 1.20.6, from the chart in `cilium/`, replaces OVN-Kubernetes **and** kube-proxy.
Neither Red Hat nor Isovalent supports this combination.

- **Images to mirror**, as `<cilium_image_registry>/cilium/<name>:<tag>` (the run logs them):

  | Source | Tag |
  |---|---|
  | `quay.io/cilium/cilium` | `v1.20.6` |
  | `quay.io/cilium/operator-generic` | `v1.20.6` |
  | `quay.io/cilium/cilium-envoy` | `v1.39.6-1797429936-be3ad306cce229ce1db92133f22896ce20ebaae8` |
  | `quay.io/cilium/hubble-relay` | `v1.20.6` |
  | `quay.io/cilium/hubble-ui` | `v0.13.7` |
  | `quay.io/cilium/hubble-ui-backend` | `v0.13.7` |

- **Open between all nodes**, bare metal added later included: UDP 8223 (the pod network),
  TCP 4240 and ICMP (health), TCP 4244 (Hubble). 8223 is not Cilium's default: on ESXi,
  pod traffic on the default port 8472 can be lost
  ([Cilium's docs](https://docs.cilium.io/en/stable/installation/k8s-install-broadcom-vmware-esxi-nsx/)).
- **Settings:** `templates/cilium-values.yaml.j2`. The pod network is the config's
  `cluster_network_cidr`. Anything else goes in `cilium_values`, Helm values merged on top:

  ```yaml
  cilium_values:
    debug: {enabled: true}
  ```

- **After the install**, Cilium is not managed by any operator. The values it was installed
  with are in `clusters/<name>/cilium-values.yaml`: render the same chart with them for a
  change or an upgrade. Hubble's certificates are valid for two years and renewed by such a render.

## MTU and clocks

- **`node_mtu`** (9000 by default) is the MTU of the VMs' network cards. OVN-Kubernetes gives the
  pods 100 less, 8900; Cilium works out its own. The distributed switch and the physical ports
  must carry it, or nodes with it cannot talk to each other: a site without jumbo frames sets
  `node_mtu: 1500`. A cluster's MTU is chosen here: changing it later is a migration.
- **`ntp_servers`**, a list per site, becomes `/etc/chrony.conf` on masters and workers, through one
  MachineConfig each (`99-master-chrony`, `99-worker-chrony`), from the first boot. Without it the
  nodes keep RHCOS's time servers, which are on the internet; the run only warns.

## What is tested

CI runs every version with both plugins inside the built image, up to the ignition configs
the VMs boot from, and checks the VMs' network file and the DNS commands (`tests/in_image.py`).
It has no vCenter: the first install of a version at a site is still the real test.
