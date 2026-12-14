{ inputs, ... }:
{
  lib,
  config,
  ...
}:
let
  prefix = config.nas.ipv6Prefix;
  domain = config.homelab.workloads.domain;
  # All-zero WireGuard keys stand in for real ones
  noKey = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=";
in
{
  # Dual-stack Cilium with network policies, a WireGuard VPN for clients, one through a VPN provider for the apps
  # that want one, and the UniFi controller
  imports = [
    inputs.homelab-networking.nixosModules.cilium
    inputs.homelab-networking.nixosModules.privacy-vpn
    inputs.homelab-networking.nixosModules.client-vpn
    inputs.homelab-networking.nixosModules.unifi
  ];
  config = {
    homelab.workloads.gatewayClassName = "cilium";
    homelab.kubernetes.submodules.instances = {
      unifi = lib.mkIf config.homelab.unifi.enable {
        config.kubernetes.resources.services.unifi.metadata.annotations."lbipam.cilium.io/ips" =
          "10.44.0.3,${prefix}:0:44:0:3";
      };
      client-vpn.config.kubernetes.resources.services.admins-vpn.metadata.annotations."lbipam.cilium.io/ips" =
        "10.45.0.2,${prefix}:0:45:0:2";
      # Plex reachable from the internet, through the router at the address of the home network: a Service of
      # its own with a fixed address, the port open to every source, and a name for it in the certificate
      plex = lib.mkIf config.homelab.plex.enable {
        config = {
          submodules.instances.plex.args.ports.web.from = [ "all" ];
          kubernetes.resources = {
            certificates.plex.spec.dnsNames = [ "plex-external.${domain}" ];
            services.plex-external = {
              metadata = {
                labels."app.kubernetes.io/name" = "plex";
                annotations = {
                  "external-dns.alpha.kubernetes.io/hostname" = "plex.${domain}";
                  "lbipam.cilium.io/ips" = "10.44.0.20,${prefix}:0:44:0:14";
                };
              };
              spec = {
                type = "LoadBalancer";
                selector."app.kubernetes.io/name" = "plex";
                ipFamilies = [
                  "IPv4"
                  "IPv6"
                ];
                ipFamilyPolicy = "RequireDualStack";
                ports = {
                  web = {
                    port = 443;
                    targetPort = 32400;
                  };
                  plex = {
                    port = 32400;
                    targetPort = 32400;
                  };
                };
              };
            };
            dNSEndpoints.plex-external.spec.endpoints = [
              {
                dnsName = "plex-external.${domain}";
                recordTTL = 300;
                recordType = "A";
                targets = [ "203.0.113.10" ];
              }
              {
                dnsName = "plex-external.${domain}";
                recordTTL = 300;
                recordType = "AAAA";
                targets = [ "${prefix}:0:44:0:14" ];
              }
            ];
          };
        };
      };
    };
    homelab = {
      cluster = {
        enableIPv4 = true;
        enableIPv6 = true;
        podCidr6 = "${prefix}:0:42::/96";
        svcCidr6 = "${prefix}:0:43::/112";
      };
      cilium = {
        enable = true;
        firewall.enable = true;
        lbIpBlock6.cidr = "${prefix}:0:44::/112";
        cidr-groups = {
          enable = true;
          localLANCIDR4 = "192.168.1.0/24";
          localLANCIDR6 = "2001:db8:1234:1::/64";
        };
        network-policies.enable = true;
      };
      unifi.enable = true;
      client-vpn = {
        enable = true;
        lbIpBlock6.cidr = "${prefix}:0:45::/112";
        groups.admins = {
          allowEgress = [
            "cluster"
            "local-lan"
          ];
          gatewayIPv4 = "10.16.189.1/24";
          gatewayIPv6 = "fd00:1234:5678::1/48";
          # The public half of the key setup-secrets asks for
          gatewayPublicKey = noKey;
          peers.laptop = {
            enable = true;
            ipv4 = "10.16.189.2/32";
            ipv6 = "fd00:1234:5678::2/128";
            publicKey = noKey;
          };
        };
      };
      # The addresses ProtonVPN gives every client. The gateway is one of its servers
      privacy-vpn = {
        enable = true;
        clientIP4 = "10.2.0.2";
        clientIP6 = "2a07:b944::2:2";
        gatewayIP4 = "10.2.0.1";
        gatewayIP6 = "2a07:b944::2:1";
        gatewayAddress = "[2001:db8::10]:51820";
        gatewayPublicKey = noKey;
        extraPeerConfig.persistentKeepalive = 25;
      };
    };
  };
}
