import json
import re

datasets = {
    "cluster": ["k3s", "data", "torrents", "usenet"],
    "media": ["movies", "tvshows"],
}


def kubectl_items(args):
    """The items of `k3s kubectl get ARGS -o json`. A read that doesn't parse is read again: one came back with bytes
    missing in the middle on a loaded host"""
    for _ in range(3):
        try:
            return json.loads(nas.succeed(f"k3s kubectl get {args} -o json"))["items"]
        except json.JSONDecodeError as e:
            error = e
    raise error


def check_pools():
    """Every dataset is unlocked and mounted where the NAS expects it"""
    for pool, children in datasets.items():
        got = nas.succeed(f"zfs get -Ho value encryption,keyformat,keystatus {pool}").split()
        assert got == ["aes-256-gcm", "hex", "available"], (pool, got)
        for child in children:
            got = nas.succeed(f"findmnt -no SOURCE /mnt/{pool}/{child}").strip()
            assert got == f"{pool}/{child}", (child, got)


def setup_secrets(waiting_for=PLEX_KEY):
    """setup-secrets --auto, failing on anything but secrets in waiting_for that couldn't be fetched, and the
    destinations skipped for them; a destination whose own command fails always fails"""
    status, out = nas.execute("setup-secrets --auto 2>&1")
    if status == 0:
        return
    failed = re.search(r"ERROR Failed (?:fetching (?P<fetching>[^;\n]*))?(?:; )?(?:storing (?P<storing>[^\n]*))?", out)
    assert failed, out
    fetching = set(filter(None, (failed["fetching"] or "").split(", ")))
    storing = set(filter(None, (failed["storing"] or "").split(", ")))
    assert fetching <= waiting_for, f"setup-secrets failed fetching {sorted(fetching - waiting_for)}:\n{out}"
    for dest in storing:
        skipped_for = set(re.findall(rf'^{re.escape(dest)}: No value for required secret "(\w+)", skipping$', out, re.M))
        assert skipped_for and skipped_for <= waiting_for and f"{dest}: Storing secret failed" not in out, (
            f"setup-secrets failed storing {dest}:\n{out}"
        )


boot_prebuilt(nas)
# The clients boot while k3s comes up; the first to use them is the firewall subtest
lan.start()
outside.start()

with subtest("storage: the pools are made at the first Secure Boot, keys sealed in the credstore, before k3s starts"):
    check_pools()
    for pool in datasets:
        nas.succeed(f"test \"$(stat -c %a /etc/credstore.encrypted/{pool}.zfs-key)\" = 600")
    nas.succeed("test \"$(stat -c %a /etc/credstore.encrypted)\" = 700")
    # Ordered before local-fs.target, so k3s never wrote to the bare mountpoint
    created = "systemctl show -p ExecMainExitTimestampMonotonic --value vm-zfs-pools"
    k3s = "systemctl show -p ExecMainStartTimestampMonotonic --value k3s"
    nas.wait_until_succeeds(f"test $({k3s}) -gt 0", timeout=300)
    nas.succeed(f"test $({created}) -lt $({k3s})")

with subtest("k3s: the node comes up dual-stack and Ready"):
    node = "k3s kubectl get node $(hostname) -o jsonpath"
    nas.wait_until_succeeds(
        f"test \"$({node}='{{.status.conditions[?(@.type==\"Ready\")].status}}')\" = True", timeout=600
    )
    # Both families, which k3s only takes with a global IPv6 address on the node
    nas.succeed(f"{node}='{{.spec.podCIDRs}}' | grep -q :")

# The prebuilt VM doesn't enable setup-secrets' units; the NAS runs them on every deploy and boot. The first run as soon
# as the node is Ready: the pods that wait for those Secrets come up while the subtests below wait on the network,
# instead of waiting on the kubelet's retries after them
# Grafana's is off with the monitoring stack, see nas-prebuilt.nix
users = ["forgejo", "ghostfolio", "immich", *SERVARR]
for ns in ["postgresql", *users]:
    nas.wait_until_succeeds(f"k3s kubectl get namespace {ns}", timeout=600)
setup_secrets(PLEX_KEY | SERVARR_KEYS)
first = postgres_password()
first_jwt = ghostfolio_jwt()

with subtest("networking: the host firewall opens the global ports to the LAN only, privacy-vpn's to any source"):
    ip = nas.succeed("ip -4 -o addr show eth1 | awk '{print $4}' | cut -d/ -f1").strip()
    # The LAN gets through once k3s listens and the policy is in place; pings are open to any source
    lan.wait_until_succeeds(f"nc -z -w 2 {ip} 6443", timeout=600)
    lan.succeed(f"nc -z -w 2 {ip} 22")
    outside.wait_until_succeeds(f"ping -c 1 -W 1 {ip}", timeout=60)
    # Cilium's host policy narrows the ports to the LAN once it's enforced; the NixOS firewall alone opens them to all.
    # On a public runner k3s may still be applying the manifests minutes after the LAN gets through
    outside.wait_until_fails(f"nc -z -w 2 {ip} 6443", timeout=600)
    outside.fail(f"nc -z -w 2 {ip} 22")
    # rtorrent's port on privacy-vpn, open to any source; nothing listens on it in the VM
    nas.succeed("k3s kubectl get ccnp host-firewall -o jsonpath='{.spec.ingress[2].toPorts[0].ports[0].port}' | grep -qx 6881")

with subtest("networking: NodePorts are served on the LAN's addresses only, not on privacy-vpn"):
    # Any key brings the interface up with its address, which is all Cilium looks at; no handshake needed
    nas.succeed(
        "mkdir -p -m 700 /etc/credstore.encrypted"
        " && head -c 32 /dev/urandom | base64 | tr -d '\\n'"
        " | systemd-creds encrypt --name=wireguard-privacy-vpn-private-key -"
        " /etc/credstore.encrypted/wireguard-privacy-vpn-private-key"
        " && systemctl restart systemd-networkd"
    )
    nas.wait_until_succeeds("ip -4 addr show privacy-vpn | grep -q 10.2.0.2", timeout=60)
    # NodePort frontends are 0.0.0.0:<port>; the node-addresses table says which addresses serve them
    addresses = "k3s kubectl -n cilium exec ds/cilium -c cilium-agent -- cilium-dbg shell -- db/show node-addresses"
    nodeport = "awk '$2 == \"true\" {print $4}'"
    nas.wait_until_succeeds(f"{addresses} | grep privacy-vpn >/dev/null", timeout=120)
    nas.succeed(f"{addresses} | {nodeport} | grep -x eth1 >/dev/null")
    nas.fail(f"{addresses} | {nodeport} | grep -x privacy-vpn >/dev/null")
    # The NodePort of k8sss, which answers once step-ca is Ready; nothing above waits for that, and this early in the
    # suite the cluster is still coming up: minutes on a public runner
    lan.wait_until_succeeds(f"nc -z -w 2 {ip} 9000", timeout=900)

with subtest("storage: the NFS exports admit loopback only"):
    # A mount of its own eth1 address comes from that address and never meets the host firewall
    nas.succeed("mkdir -p /tmp/nfs && mount -t nfs 127.0.0.2:/mnt/cluster/data /tmp/nfs && umount /tmp/nfs")
    nas.fail(f"timeout 60 mount -t nfs {ip}:/mnt/cluster/data /tmp/nfs")

with subtest("apps: the apps get their PostgreSQL passwords and databases, log in and hold their schemas"):
    setup_secrets(PLEX_KEY | SERVARR_KEYS)
    check_ghostfolio_jwt(first_jwt)
    check_postgres_users(users, [f"{app}-log" for app in SERVARR], first)
    check_servarr_schemas()

check_docs()

with subtest("apps: every workload rolls out with Ready pods, every HTTPRoute is accepted with a backend that answers"):
    # admins-vpn needs its WireGuard key, which setup-secrets asks for; any 32 bytes make one. What client-vpn does with
    # it is networking's own test
    nas.wait_until_succeeds("k3s kubectl get namespace client-vpn", timeout=600)
    nas.succeed(
        "k3s kubectl -n client-vpn create secret generic client-vpn-private-keys"
        " --from-literal=admins=$(head -c 32 /dev/urandom | base64) --dry-run=client -o yaml"
        " | k3s kubectl apply -f -"
    )
    # Workloads that can't come up in the VM, and why
    expected_down = {
        "external-dns/Deployment/external-dns": "no DNS provider API to reach",
        "plex/Deployment/plex": "its TLS certificate comes from ACME, and its API key Secrets from a claimed server",
    }

    def not_ready():
        """namespace/kind/name of each workload short of its desired Ready replicas"""
        items = kubectl_items("deploy,statefulset,daemonset -A")
        down = set()
        for item in items:
            spec, status = item["spec"], item.get("status", {})
            if item["kind"] == "DaemonSet":
                want, ready = status.get("desiredNumberScheduled", 0), status.get("numberReady", 0)
            else:
                want, ready = spec.get("replicas", 1), status.get("readyReplicas", 0)
            if ready < want:
                down.add(f"{item['metadata']['namespace']}/{item['kind']}/{item['metadata']['name']}")
        return down

    try:
        retry(lambda _: not_ready() == set(expected_down), timeout_seconds=900)
    except Exception:
        down = not_ready()
        nas.execute(
            "k3s kubectl get pods -A -o wide >&2;"
            " k3s kubectl get events -A --field-selector type=Warning --sort-by=.lastTimestamp | tail -50 >&2"
        )
        for workload in sorted(down - set(expected_down)):
            ns, kind, name = workload.split("/")
            nas.execute(f"k3s kubectl -n {ns} logs {kind.lower()}/{name} --all-containers --tail=40 >&2")
            nas.execute(f"k3s kubectl -n {ns} logs {kind.lower()}/{name} --all-containers --previous --tail=40 >&2")
        raise AssertionError(f"down: {sorted(down - set(expected_down))}, up: {sorted(set(expected_down) - down)}")
    routes = kubectl_items("httproute -A")
    assert routes, "no HTTPRoutes"
    for route in routes:
        ns, name = route["metadata"]["namespace"], route["metadata"]["name"]
        conditions = {
            c["type"]: c["status"] for parent in route.get("status", {}).get("parents", []) for c in parent["conditions"]
        }
        assert conditions.get("Accepted") == "True" and conditions.get("ResolvedRefs") == "True", (ns, name, conditions)
        if any(down.startswith(f"{ns}/") for down in expected_down):
            continue
        for rule in route["spec"].get("rules", []):
            for ref in rule.get("backendRefs", []):
                ip = nas.succeed(f"k3s kubectl -n {ns} get svc {ref['name']} -o jsonpath='{{.spec.clusterIP}}'").strip()
                # Any HTTP response; 000 means nothing answered
                code = nas.succeed(
                    f"curl -s -o /dev/null -m 10 -w '%{{http_code}}' http://{ip}:{ref['port']}/ || true"
                ).strip()
                assert code not in ("", "000"), (ns, name, ref, code)
    # Some keys only exist once their app has started (SABnzbd writes its API key on first start), so like the next
    # deploy, a second run picks up what the first one in the postgresql subtest skipped
    setup_secrets()
    # Every Job (integrations, configuration) completes, but those that can't in the VM, and why, by name prefix (a
    # CronJob's Jobs carry the schedule time)
    expected_failed = {
        "plex/configure": "plex is down, see expected_down",
        "radarr/notification-targets": "needs PLEX_API_KEY, a key read from the running Plex, see expected_down",
        "sonarr/notification-targets": "needs PLEX_API_KEY, a key read from the running Plex, see expected_down",
        "ghostfolio/sync-accounts-": "needs GHOSTFOLIO_TOKEN, a token made in Ghostfolio's UI",
        "homepage/create-ghostfolio-api-token": "needs GHOSTFOLIO_TOKEN, a token made in Ghostfolio's UI",
    }

    def jobs():
        """namespace/name of each Job to complete, failed or still going"""
        items = kubectl_items("jobs -A")
        state = {}
        for job in items:
            conditions = {c["type"]: c["status"] for c in job.get("status", {}).get("conditions", [])}
            if conditions.get("Complete") != "True":
                state[f"{job['metadata']['namespace']}/{job['metadata']['name']}"] = (
                    "failed" if conditions.get("Failed") == "True" else "running"
                )
        return state

    def expected(job):
        return any(job.startswith(prefix) for prefix in expected_failed)

    try:
        retry(lambda _: all(state != "running" or expected(job) for job, state in jobs().items()), timeout_seconds=600)
    except Exception:
        pass  # Still running after 10 minutes counts as not completing
    failed = {job for job in jobs() if not expected(job)}
    for job in sorted(failed):
        ns, name = job.split("/")
        nas.execute(f"k3s kubectl -n {ns} describe job/{name} | tail -20 >&2")
        # logs job/NAME picks its first pod; the last attempt is the one to read
        nas.execute(
            f"k3s kubectl -n {ns} logs --all-containers --tail=60"
            f" $(k3s kubectl -n {ns} get pods -l job-name={name} --sort-by=.metadata.creationTimestamp -o name | tail -1) >&2"
        )
    assert not failed, f"Jobs that didn't complete: {sorted(failed)}"

check_forgejo()

with subtest("shutdown: a reboot drains the node first, leaving no Failed pods and no cordon"):
    # What has to survive the reboot on the cluster pool
    nas.succeed("touch /mnt/cluster/data/reboot-marker")
    nas.wait_until_succeeds("k3s kubectl -n cilium rollout status deploy/cilium-operator --timeout=10s", timeout=300)
    # Through logind, which sends PrepareForShutdown; the driver's reboot() presses Ctrl+Alt+Del, which doesn't
    nas.execute("systemctl reboot >/dev/null 2>&1 &")
    nas.connected = False
    nas.wait_for_unit("multi-user.target")
    node = "k3s kubectl get node $(hostname) -o jsonpath"
    nas.wait_until_succeeds(
        f"test \"$({node}='{{.spec.unschedulable}},{{.metadata.annotations.cluster\\.local/drained-for-shutdown}}')\" = ,",
        timeout=600,
    )
    nas.fail(
        "k3s kubectl get pods -A -o jsonpath='{range .items[*]}{.status.reason}{\"\\n\"}{end}'"
        " | grep -x 'NodeShutdown\\|Terminated'"
    )
    nas.succeed("journalctl -b -1 -u k3s-drain | grep -q 'drained'")

with subtest("storage: after a reboot the pools import from the cache, keys load through the TPM, data survives"):
    nas.succeed("systemctl show -p ConditionResult --value vm-zfs-pools | grep -qx no")
    nas.succeed("systemctl is-active zfs-import-cache.service")
    for pool in datasets:
        unit = f"zfs-load-encrypted-key@{pool}.service"
        nas.succeed(f"systemctl show -p Result --value {unit} | grep -qx success")
        nas.succeed(f"test $(systemctl show -p ExecMainExitTimestampMonotonic --value {unit}) -gt 0")
        for child in datasets[pool]:
            nas.succeed(f"systemctl is-active mnt-{pool}-{child}.mount")
    check_pools()
    nas.succeed("test -f /mnt/cluster/data/reboot-marker")
