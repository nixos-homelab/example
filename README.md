# nixos-homelab example

An example NixOS configuration for a NAS that runs the
[nixos-homelab](https://github.com/nixos-homelab) modules on a single-node k3s
cluster: media, monitoring, finance and personal apps and a Git forge, with ZFS
storage and WireGuard VPNs.

Every parameter is a placeholder (`example.org`, documentation IP ranges,
all-zero WireGuard keys, an SSH key nobody holds), so it evaluates and runs in
a VM, but it can't take over a real NAS until you replace them. Read it as a
starting point for your own configuration; the options are documented in each
repository.

## Layout

- `nix/hosts/nas/`: the NAS on real hardware, and in two VMs that stand in for
  it.
- `nix/profiles/role/nas/`: what the NAS runs, in all three. Storage, cluster,
  networking and apps each have a file.
- `nix/profiles/target/`: what differs between the hardware and the VMs.
- `nix/profiles/installer/`: the installer ISO and a VM to run it in.

A host runs the workloads it imports: each file in `nix/profiles/role/nas/`
imports the ones of its area from the `nixosModules` of the homelab repos, and
the options under `homelab.<workload>` only configure them. A workload brings
the ones it depends on (Flood brings rtorrent, Plex and UniFi bring
cert-manager), so the list names the main workloads and not every integration.
`homelab.<workload>.enable = false` turns an imported one off, as the VM test
does for UniFi and the monitoring stack.

## Run it

The NAS in a VM, from a prebuilt disk image (log in as `admin`, password
`test`):

```sh
nix run .#nas-prebuilt
```

An unattended install of the NAS into a VM:

```sh
nix run .#nas-installer
```

## Make it yours

1. Replace the placeholders: the host and cluster domains in `nix/hosts/nas/`,
   the SSH key in `nix/profiles/base.nix`, the addresses and keys in
   `nix/profiles/role/nas/networking.nix`, the accounts in
   `nix/profiles/role/nas/workloads.nix`, `repoUrl` in
   `nix/profiles/installer/iso.nix`.
2. Build the installer ISO with `nix build .#installer-iso` and install from
   it.
3. Make the encrypted ZFS pools `cluster` and `media` and their datasets, the
   way `nix/hosts/nas/vm-prebuilt.nix` does on the disks of the VM.
4. setup-secrets asks for the admin password, the pool keys, the WireGuard and
   DNS provider keys and the rest, and puts each where it belongs.
5. Deploy changes from the devshell (`nix develop`) with `deploy`.

## Checks

`nix flake check` validates the manifests the NAS sends to k3s against the
Kubernetes and CRD schemas, and that every image comes preloaded from Nix. It
takes minutes.

`nix build .#nixosTests.nas-prebuilt` boots the prebuilt VM under the NixOS
test driver (`nix/tests/nas-prebuilt.py`) and checks storage, networking, k3s,
the apps and a reboot. It needs KVM and takes the better part of an hour when
the system changed. CI runs both.

The driver owns the boot sequence, network topology and reboot. The suite
in `nix/flake-module.nix` loads application checks from the locked inputs.
For example, the Forgejo push test lives in
`development/nix/modules/forgejo/test-nas.py`. To try a change to it from
a sibling checkout, run
`nix build -L --no-link .#nixosTests.nas-prebuilt --override-input homelab-development ../development`.

To work on the tests, keep the VM running and send it scripts from the
devshell:

```sh
vm-test start nas
vm-test exec nas <<<'nas.succeed("zpool status")'
vm-test stop nas
```
