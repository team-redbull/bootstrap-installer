# OpenShift versions and network plugins

One image installs OpenShift 4.20, 4.22 and 5.0, each with OVN-Kubernetes or with
open-source Cilium. Both are chosen in the site profile or the cluster config:

```yaml
openshift_version: "5.0"      # a minor, IN QUOTES (YAML reads 4.20 as 4.2); default "4.20"
cni: Cilium                   # default OVNKubernetes
cilium_image_registry: mirror.registry.example.local:5000   # only for Cilium
```

A config that sets none of these installs what it did before: 4.20 with OVN-Kubernetes.

## Versions

| `openshift_version` | Release in the image | Nodes run | Images come from |
|---|---|---|---|
| `"4.20"` | 4.20.51 | RHCOS 9 | `quay.io/openshift-release-dev/ocp-v4.0-art-dev` |
| `"4.22"` | 4.22.27 | RHCOS 9 | `quay.io/openshift-release-dev/ocp-v4.0-art-dev` |
| `"5.0"` | 5.0.6 | RHCOS 10 | `quay.io/openshift-release-dev/ocp-v5.0-art-dev` |

`openshift-install` installs exactly the release it was built from. The image's releases
are `OCP_VERSIONS` in `.github/workflows/image.yml`; the run logs the one it uses.

### Before the first install of a version

1. **Mirror that exact release**, with its signatures. From 4.21 on, nodes refuse release
   images whose sigstore signature is not in the mirror ("A signature was required"):
   `oc-mirror` v2 copies the signatures; with `oc adm release mirror` or `oc image mirror`,
   copy the `sha256-<digest>.sig` tags too.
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
    MTU: 8950
  ```

- **After the install**, Cilium is not managed by any operator. The values it was installed
  with are in `clusters/<name>/cilium-values.yaml`: render the same chart with them for a
  change or an upgrade. Hubble's certificates are valid for two years and renewed by such a render.

## What is tested

CI runs every version with both plugins inside the built image, up to the ignition configs
the VMs boot from, and checks the VMs' network file and the DNS commands (`tests/in_image.py`).
It has no vCenter: the first install of a version at a site is still the real test.
