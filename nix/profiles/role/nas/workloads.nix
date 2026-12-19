{ inputs, ... }:
{
  config,
  ...
}:
let
  # The pods mount the media library and the download directories from the NAS itself
  nfs = path: {
    server = "${config.networking.hostName}.${config.homelab.workloads.domain}";
    inherit path;
  };
in
{
  # The apps, on a homepage of links to them
  imports = [
    inputs.homelab-storage.nixosModules.postgresql
    inputs.homelab-storage.nixosModules.redis
    inputs.homelab-media.nixosModules.flood
    inputs.homelab-media.nixosModules.plex
    inputs.homelab-media.nixosModules.prowlarr
    inputs.homelab-media.nixosModules.radarr
    inputs.homelab-media.nixosModules.rtorrent
    inputs.homelab-media.nixosModules.sabnzbd
    inputs.homelab-media.nixosModules.sonarr
    inputs.homelab-shared.nixosModules.homepage
    inputs.homelab-monitoring.nixosModules.alloy
    inputs.homelab-monitoring.nixosModules.grafana
    inputs.homelab-monitoring.nixosModules.loki
    inputs.homelab-monitoring.nixosModules.node-exporter
    inputs.homelab-monitoring.nixosModules.mimir
    inputs.homelab-monitoring.nixosModules.smartctl-exporter
    inputs.homelab-monitoring.nixosModules.zfs-exporter
    inputs.homelab-finance.nixosModules.actualbudget
    inputs.homelab-finance.nixosModules.ghostbudget
    inputs.homelab-finance.nixosModules.ghostfolio
    inputs.homelab-personal.nixosModules.syncthing
    inputs.homelab-personal.nixosModules.imap-backup
    inputs.homelab-personal.nixosModules.immich
    inputs.homelab-development.nixosModules.forgejo
    inputs.homelab-docs.nixosModules.docs
  ];
  config.homelab = {
    homepage = {
      sections.Media = {
        sort = 10;
        layout.style = "row";
        layout.columns = 3;
      };
      sections.Personal.sort = 20;
      sections.Finance.sort = 30;
      sections.Development.sort = 40;
      sections.Networking.sort = 50;
      sections.Monitoring.sort = 60;
    };
    imap-backup.accounts.mail = {
      username = "admin@example.org";
      mirrorMode = true;
      multiFetchSize = 10;
      server = "imap.example.org";
    };
    plex = {
      volumes."/mnt/media/movies".nfs = nfs "/mnt/media/movies";
      volumes."/mnt/media/tvshows".nfs = nfs "/mnt/media/tvshows";
    };
    ghostfolio = {
      importSchedule = "5,35 8-23 * * *";
      # The Sync ID of the budget, under Settings > Advanced in Actual, and which accounts in it go to which in Ghostfolio
      actualBudgetSyncId = "00000000-0000-0000-0000-000000000000";
      actualBudgetSyncMap = {
        Checking = "Checking";
        Brokerage = {
          ghostfolioName = "Brokerage";
          factor = 0.134228188;
        };
      };
    };
    downloadClients.Flood.priority = 50;
    rtorrent.downloadsVolume.nfs = nfs "/mnt/cluster/torrents";
    sabnzbd.downloadsVolume.nfs = nfs "/mnt/cluster/usenet";
    sonarr.volumes."/mnt/media/tvshows".nfs = nfs "/mnt/media/tvshows";
    radarr.volumes."/mnt/media/movies".nfs = nfs "/mnt/media/movies";
    grafana = {
      # A dashboard of your own, written with the builders of homelab-monitoring's lib.grafana
      dashboards.example.dashboard =
        with inputs.homelab-monitoring.lib.grafana;
        dashboard {
          name = "example";
          title = "Example";
          layout = autoGrid { } [
            (stat {
              title = "Targets up";
              queries = [ (prom "sum(up)" { instant = true; }) ];
            })
            (timeseries {
              title = "Targets up by job";
              queries = [ (prom "sum by (job) (up)" { legend = "{{job}}"; }) ];
            })
          ];
        };
      homeDashboard = "example";
    };
  };
}
