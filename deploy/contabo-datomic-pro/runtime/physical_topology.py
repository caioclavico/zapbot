"""Non-signing physical topology preflight for a future Contabo controller.

Pure verifier plus bounded read-only local Docker inventory adapter. No CLI,
signing key, claim creation, Docker writes, startup, release or authority.
The plan must be independently reviewed and bound to the existing durable
claim. A successful inventory is not a source fence or import proof.
"""
import hashlib
import json
import os
import re
import socket
import select
import time
import stat
import subprocess
from pathlib import Path, PurePosixPath

from physical_claim import ClaimRefused, witness_pins, read_root_claim

PRODUCTION_ROOT = PurePosixPath("/opt/odisseu-contabo-production")
DOCKER = "/usr/bin/docker"
SOCKET = "/var/run/docker.sock"
ROLES = ("postgres", "transactor", "peer", "writer", "native-reader")
ROLE_NETS = {"postgres": {"storage"}, "transactor": {"storage"}, "peer": {"storage", "client"},
             "writer": {"client"}, "native-reader": {"storage"}}
ROLE_SECRETS = {
    "postgres": {"pg_admin", "pg_cert", "pg_key", "datomic_password"},
    "transactor": {"datomic_password", "pg_ca"},
    "peer": {"datomic_password", "pg_ca", "peer_access", "peer_secret"},
    "writer": {"peer_access", "peer_secret", "bridge_http_token", "bridge_maintenance_token"},
    "native-reader": {"datomic_password", "pg_ca"},
}
# Fixed deployment-specific paths; no parent directory secret mount, Docker socket
# or caller-selected host path. All keys are mount destinations.
ROLE_EXTRA_BINDS = {
    "postgres": {},
    "transactor": {},
    "peer": {},
    "writer": {"/state": ("state", True), "/witness": ("witness-public", False)},
    "native-reader": {"/proof-output": ("native-proof", True)},
}
ROLE_TMPFS = {
    "postgres": {"/tmp", "/var/run/postgresql"},
    "transactor": {"/tmp"},
    "peer": {"/tmp"},
    "writer": {"/tmp"},
    "native-reader": {"/tmp"},
}
DANGEROUS_CAPS = {"ALL", "SYS_ADMIN", "NET_ADMIN", "SYS_PTRACE", "DAC_READ_SEARCH", "DAC_OVERRIDE"}
PLAN_KEYS = {"version", "host_id", "host_boot_id", "storage_id", "docker_root", "networks", "roles"}
ROLE_KEYS = {"id", "image_id", "user", "command_sha256", "env_keys", "env_sha256", "mounts_sha256"}
INSPECT_MAX = 16 * 1024 * 1024
VOLUME_ROOT = PurePosixPath("/var/lib/docker/volumes")


class TopologyRefused(RuntimeError):
    pass


def need(ok):
    if not ok:
        raise TopologyRefused("physical_topology_refused")


def sha(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-f]{64}", value))


def image(value):
    return isinstance(value, str) and value.startswith("sha256:") and sha(value[7:])


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def canonical_path(value):
    need(isinstance(value, str) and value.startswith("/") and "//" not in value)
    p = PurePosixPath(value)
    need(".." not in p.parts and str(p) == value)
    return p


def overlaps(a, b):
    a, b = canonical_path(a), canonical_path(b)
    return a == b or a in b.parents or b in a.parents


def volume_name(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value))


def volume_path(name):
    need(volume_name(name))
    return str(VOLUME_ROOT / name / "_data")


def _safe_caps(caps):
    need(isinstance(caps, list) and all(isinstance(x, str) for x in caps))
    return not ({x.upper().removeprefix("CAP_") for x in caps} & DANGEROUS_CAPS)


def _env_keys(env, role):
    need(isinstance(env, list) and all(isinstance(e, str) and "=" in e for e in env))
    keys = [e.split("=", 1)[0] for e in env]
    need(len(keys) == len(set(keys)))
    need(all(re.fullmatch(r"[A-Z_][A-Z0-9_]*", k) for k in keys))
    # Secrets are files, never env values. Source values never leave this function.
    forbidden = {k for k in keys if (re.search(r"(TOKEN|PASSWORD|SECRET|ACCESS_KEY)", k)
                                      and not k.endswith("_FILE")) or k.startswith("DOCKER_")}
    need(not forbidden)
    for e in env:
        k, val = e.split("=", 1)
        if k.endswith("_FILE"):
            need(val in {"/run/secrets/" + name for name in ROLE_SECRETS[role]})
        if k in {"ODISSEU_WHATSAPP_ENABLED", "WHATSAPP_ENABLED", "WA_ENABLED"}:
            need(val in {"0", "false", "off"})
    return sorted(keys)


def _normalized_mounts(container, role, storage_id):
    mounts = container["Mounts"]
    need(isinstance(mounts, list))
    result = []
    expected_secrets = ROLE_SECRETS[role]
    seen_secrets = set()
    seen_dest = set()
    pg_volume = False
    for m in mounts:
        typ, target = m["Type"], m["Destination"]
        canonical_path(target)
        need(target not in seen_dest)
        seen_dest.add(target)
        need(type(m["RW"]) is bool)
        if typ == "bind":
            source = canonical_path(m["Source"])
            need(m["Propagation"] in {"rprivate", "private"})
            if target.startswith("/run/secrets/"):
                key = PurePosixPath(target).name
                need(key in expected_secrets and target == "/run/secrets/" + key
                     and source == PRODUCTION_ROOT / "secrets" / key and not m["RW"])
                seen_secrets.add(key)
            else:
                extra = ROLE_EXTRA_BINDS[role].get(target)
                need(extra is not None and source == PRODUCTION_ROOT / extra[0] and m["RW"] == extra[1])
            result.append({"type": typ, "source": str(source), "target": target, "rw": m["RW"]})
        elif typ == "volume":
            need(role == "postgres" and target == "/var/lib/postgresql/data"
                 and m["Name"] == storage_id and m["Source"] == volume_path(storage_id) and m["RW"] and not pg_volume)
            pg_volume = True
            result.append({"type": typ, "name": m["Name"], "source": m["Source"], "target": target, "rw": True})
        elif typ == "tmpfs":
            need(target in ROLE_TMPFS[role])
            result.append({"type": typ, "target": target, "rw": m["RW"]})
        else:
            need(False)
    need(seen_secrets == expected_secrets)
    need(set(ROLE_EXTRA_BINDS[role]).issubset(seen_dest))
    need(pg_volume == (role == "postgres"))
    # Some Engine versions express tmpfs only in HostConfig.Tmpfs, so validate
    # that field independently in the role policy.
    return sorted(result, key=lambda v: v["target"])


def _role(container, role, plan, networks, phase):
    expected = plan["roles"][role]
    need(container["Id"] == expected["id"] and container["Image"] == expected["image_id"])
    cfg, host, state = container["Config"], container["HostConfig"], container["State"]
    need(cfg["User"] == expected["user"] and re.fullmatch(r"[1-9][0-9]*:[1-9][0-9]*", cfg["User"]))
    need(digest({"entrypoint": cfg["Entrypoint"], "cmd": cfg["Cmd"]}) == expected["command_sha256"])
    need(_env_keys(cfg["Env"], role) == expected["env_keys"] and digest(sorted(cfg["Env"])) == expected["env_sha256"])
    need(host["Privileged"] is False and host["ReadonlyRootfs"] is True)
    need(host["CapDrop"] == ["ALL"] and not host["CapAdd"])
    security = host["SecurityOpt"]
    nnp = {"no-new-privileges", "no-new-privileges:true", "no-new-privileges=true"}
    need(isinstance(security, list) and len(set(security) & nnp) == 1
         and not any("unconfined" in x or (x.startswith("no-new-privileges") and x not in nnp) for x in security))
    need(not host["PortBindings"] and not host["PublishAllPorts"])
    need(host["NetworkMode"] not in {"host", "none", "bridge", "default"} and
         not str(host["NetworkMode"]).startswith("container:"))
    need(all(host[k] != "host" and not str(host[k]).startswith("container:") for k in ("PidMode", "IpcMode", "UTSMode")))
    need(not host["VolumesFrom"])
    need(not host["Devices"] and not host["DeviceRequests"] and not host["Links"]
         and not host["DeviceCgroupRules"] and not host["Sysctls"] and host["Runtime"] in {"", "runc"})
    need(host["RestartPolicy"]["Name"] in {"", "no"})
    need(type(host["Memory"]) is int and host["Memory"] > 0
         and type(host["NanoCpus"]) is int and host["NanoCpus"] > 0
         and type(host["PidsLimit"]) is int and 1 <= host["PidsLimit"] <= 512)
    need(set((host["Tmpfs"] or {}).keys()).issubset(ROLE_TMPFS[role]))
    netids = {x["NetworkID"] for x in container["NetworkSettings"]["Networks"].values()}
    need(netids == {networks[n] for n in ROLE_NETS[role]})
    ports = container["NetworkSettings"]["Ports"] or {}
    need(all(v is None or v == [] for v in ports.values()))
    running = (role in {"postgres", "transactor"} or
               (phase == "active" and role in {"peer", "writer"}))
    # Native-reader must be stopped for these stable observations; it is an
    # explicit separate controller step, not a permanent alternative client.
    need(type(container["RestartCount"]) is int and container["RestartCount"] == 0)
    need(type(state["Pid"]) is int and (state["Pid"] > 0 if running else state["Pid"] == 0))
    for field in ("StartedAt", "FinishedAt"):
        need(isinstance(state[field], str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?Z", state[field]))
    need(state["Running"] is running and state["OOMKilled"] is False
         and state["Restarting"] is False and state["Paused"] is False)
    need(state["Status"] == "running" if running else state["Status"] in {"created", "exited"})
    if role == "postgres":
        need(state["Health"]["Status"] == "healthy")
    need(digest(_normalized_mounts(container, role, plan["storage_id"])) == expected["mounts_sha256"])


def _foreign(container, protected_networks, storage_id, volumes):
    """Even stopped foreign holders cannot retain protected mounts/networks."""
    host = container["HostConfig"]
    networks = container["NetworkSettings"]["Networks"]
    need(not ({x["NetworkID"] for x in networks.values()} & protected_networks))
    need(host["Privileged"] is False and _safe_caps(host["CapAdd"] or []))
    need(host["NetworkMode"] != "host" and not str(host["NetworkMode"]).startswith("container:"))
    need(all(host[k] != "host" and not str(host[k]).startswith("container:") for k in ("PidMode", "IpcMode", "UTSMode")))
    need(not host["VolumesFrom"])
    need(not host["Devices"] and not host["DeviceRequests"] and not host["DeviceCgroupRules"]
         and not host["Sysctls"] and host["Runtime"] in {"", "runc"})
    need(not any("unconfined" in x for x in host["SecurityOpt"] or []))
    for m in container["Mounts"]:
        typ = m["Type"]
        if typ == "volume":
            need(m["Name"] != storage_id and m["Name"] in volumes and m["Source"] == volume_path(m["Name"]))
        elif typ == "bind":
            src = str(canonical_path(m["Source"]))
            need(m["Propagation"] in {"rprivate", "private"})
            need(not any(overlaps(src, str(p)) for p in (PRODUCTION_ROOT, PurePosixPath("/run"),
                       PurePosixPath("/var/run"), PurePosixPath("/var/lib/docker"), PurePosixPath("/proc"),
                       PurePosixPath("/sys"), PurePosixPath("/dev"))))
        else:
            need(typ == "tmpfs")


def verify_topology(plan, receipt, snapshot, phase):
    """Return only non-authoritative, static topology digest; never raw metadata.

    snapshot must come from the trusted root collector or disposable tests.
    A caller-supplied snapshot is NOT proof and cannot produce a lease/signature.
    """
    try:
        pins = witness_pins(receipt)
        need(phase in {"prepared", "active"})
        need(isinstance(plan, dict) and set(plan) == PLAN_KEYS and type(plan["version"]) is int and plan["version"] == 1)
        need(plan["host_id"] == pins["host-id"] and plan["host_boot_id"] == pins["host-boot-id"]
             and plan["storage_id"] == pins["storage-id"] and
             plan["storage_id"] == "odisseu-contabo-production_pg" and digest(plan) == pins["topology-sha256"])
        need(snapshot["host_id"] == plan["host_id"] and snapshot["host_boot_id"] == plan["host_boot_id"]
             and plan["docker_root"] == "/var/lib/docker" and snapshot["docker_root"] == plan["docker_root"])
        need(set(plan["networks"]) == {"storage", "client"} and
             all(sha(x) for x in plan["networks"].values()) and len(set(plan["networks"].values())) == 2)
        need(set(plan["roles"]) == set(ROLES))
        role_ids = {}
        for role, expected in plan["roles"].items():
            need(set(expected) == ROLE_KEYS and sha(expected["id"]) and image(expected["image_id"])
                 and sha(expected["command_sha256"]) and sha(expected["mounts_sha256"]) and sha(expected["env_sha256"]))
            need(isinstance(expected["env_keys"], list) and expected["env_keys"] == sorted(set(expected["env_keys"])))
            role_ids[role] = expected["id"]
        need(len(set(role_ids.values())) == len(ROLES))
        need(role_ids["writer"] == pins["writer-container-id"] and role_ids["peer"] == pins["peer-container-id"])
        containers = snapshot["containers"]
        need(isinstance(containers, list) and len(containers) <= 128)
        by_id = {x["Id"]: x for x in containers}
        need(len(by_id) == len(containers) and all(sha(x) for x in by_id))
        need(set(role_ids.values()).issubset(by_id))
        volumes = {v["Name"]: v for v in snapshot["volumes"]}
        need(len(volumes) == len(snapshot["volumes"]) <= 128 and plan["storage_id"] in volumes)
        for name, v in volumes.items():
            # No aliases/custom bind drivers: the named-volume identity is not
            # proof unless its actual local Driver/Options/Mountpoint agree.
            need(volume_name(name) and v["Driver"] == "local" and v["Scope"] == "local"
                 and not v["Options"] and v["Mountpoint"] == volume_path(name))
        protected_networks = set(plan["networks"].values())
        actual_nets = {n["Id"]: n for n in snapshot["networks"]}
        need(set(actual_nets) == protected_networks and len(snapshot["networks"]) == 2)
        for kind, net_id in plan["networks"].items():
            n = actual_nets[net_id]
            need(n["Internal"] is True and n["Driver"] == "bridge" and n["Scope"] == "local"
                 and n["Ingress"] is False and n["Attachable"] is False and n["EnableIPv6"] is False)
            # Docker shows active endpoints separately from stopped container
            # configurations. Both must agree, with no hidden holder.
            required = {role_ids[r] for r in ROLES if kind in ROLE_NETS[r]
                        and by_id[role_ids[r]]["State"]["Running"]}
            entries = n["Containers"] or {}
            need(set(entries) == required)
            endpoint_ids = []
            for cid in required:
                matches = [x for x in by_id[cid]["NetworkSettings"]["Networks"].values() if x["NetworkID"] == net_id]
                need(len(matches) == 1 and sha(matches[0]["EndpointID"])
                     and entries[cid]["EndpointID"] == matches[0]["EndpointID"])
                endpoint_ids.append(matches[0]["EndpointID"])
            need(len(set(endpoint_ids)) == len(endpoint_ids))
        for role, cid in role_ids.items():
            _role(by_id[cid], role, plan, plan["networks"], phase)
        for cid, c in by_id.items():
            if cid not in role_ids.values():
                _foreign(c, protected_networks, plan["storage_id"], volumes)
        return {"status": "TOPOLOGY_VERIFIED_NO_AUTHORITY", "phase": phase,
                "topology_sha256": digest(plan), "claim_sha256": pins["claim-sha256"]}
    except (KeyError, TypeError, ValueError, AttributeError, ClaimRefused):
        raise TopologyRefused("physical_topology_refused") from None


def _allowed_docker_read(args):
    return (args == ["container", "ls", "-a", "-q", "--no-trunc"] or args == ["volume", "ls", "-q"] or args == ["info", "--format", "{{.DockerRootDir}}"] or
            (isinstance(args, list) and args[:2] == ["volume", "inspect"] and
             1 <= len(args[2:]) <= 128 and all(volume_name(x) for x in args[2:]) and len(set(args[2:])) == len(args[2:])) or
            (isinstance(args, list) and args[:2] in (["container", "inspect"], ["network", "inspect"])
             and 1 <= len(args[2:]) <= 128 and all(sha(x) for x in args[2:])
             and len(set(args[2:])) == len(args[2:])))


def _bounded_output(argv):
    """Limit bytes while reading, not only after collecting subprocess output."""
    deadline = time.monotonic() + 10
    with subprocess.Popen(argv, env={"PATH": "/usr/bin:/bin", "LANG": "C"},
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as p:
        out = bytearray()
        try:
            while True:
                remaining = deadline - time.monotonic()
                need(remaining > 0 and bool(select.select([p.stdout], [], [], remaining)[0]))
                chunk = os.read(p.stdout.fileno(), min(65536, INSPECT_MAX-len(out)+1))
                if not chunk:
                    break
                out.extend(chunk)
                need(len(out) <= INSPECT_MAX)
            need(p.wait(timeout=max(0.01, deadline-time.monotonic())) == 0)
            return bytes(out)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=2)


def _docker_read(args):
    need(_allowed_docker_read(args))
    # Root-only local Unix endpoint, with no ambient client config/TLS selector.
    need(os.geteuid() == 0)
    st = os.stat(SOCKET)
    need(stat.S_ISSOCK(st.st_mode) and st.st_uid == 0 and not (st.st_mode & 0o007))
    bin_stat = os.stat(DOCKER)
    need(stat.S_ISREG(bin_stat.st_mode) and bin_stat.st_uid == 0 and not (bin_stat.st_mode & 0o022))
    need(not any(k.startswith("DOCKER_") or k.startswith("COMPOSE_") for k in os.environ))
    try:
        return _bounded_output([DOCKER, "--host", "unix:///var/run/docker.sock", *args])
    except (OSError, subprocess.SubprocessError):
        raise TopologyRefused("physical_topology_refused") from None


def _json_unique(pairs):
    result = {}
    for k, v in pairs:
        need(k not in result)
        result[k] = v
    return result


def collect_local_inventory(plan):
    """Future root-only collector, exactly list/inspect; not invoked by tests or CLI.

    Inspect data may contain private config; it stays in memory, never emitted,
    persisted or logged. The calling controller must have separate authorization.
    """
    need(isinstance(plan, dict) and set(plan.get("networks", {})) == {"storage", "client"})
    network_ids = list(plan["networks"].values())
    need(len(set(network_ids)) == 2 and all(sha(x) for x in network_ids))
    try:
        docker_root = _docker_read(["info", "--format", "{{.DockerRootDir}}"]).decode("ascii").strip()
        need(docker_root == "/var/lib/docker")
        ids = _docker_read(["container", "ls", "-a", "-q", "--no-trunc"]).decode("ascii").splitlines()
        need(1 <= len(ids) <= 128 and len(set(ids)) == len(ids) and all(sha(x) for x in ids))
        containers = json.loads(_docker_read(["container", "inspect", *ids]), object_pairs_hook=_json_unique)
        networks = json.loads(_docker_read(["network", "inspect", *network_ids]), object_pairs_hook=_json_unique)
        need(isinstance(containers, list) and {x["Id"] for x in containers} == set(ids))
        need(isinstance(networks, list) and {x["Id"] for x in networks} == set(network_ids))
        names = _docker_read(["volume", "ls", "-q"]).decode("ascii").splitlines()
        need(1 <= len(names) <= 128 and len(set(names)) == len(names) and all(volume_name(x) for x in names))
        volumes = json.loads(_docker_read(["volume", "inspect", *names]), object_pairs_hook=_json_unique)
        need(isinstance(volumes, list) and {v["Name"] for v in volumes} == set(names))
        for v in volumes:
            v["Mountpoint"] = str(Path(v["Mountpoint"]).resolve(strict=True))
        # Resolve real host bind paths (metadata only) so a foreign mount of an
        # alternate symlink path cannot hide protected storage/socket overlap.
        for c in containers:
            for mount in c["Mounts"]:
                if mount["Type"] in {"bind", "volume"}:
                    source = mount["Source"]
                    resolved = str(Path(source).resolve(strict=True))
                    mount["Source"] = resolved
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        return {"host_id": socket.gethostname(), "host_boot_id": boot, "docker_root": docker_root,
                "containers": containers, "networks": networks, "volumes": volumes}
    except (OSError, KeyError, TypeError, ValueError, UnicodeError):
        raise TopologyRefused("physical_topology_refused") from None


def verify_local_preflight(plan, phase):
    """Root-only actual read-only inventory composition, intentionally no grant.

    Trusted root may invoke this only with the independently reviewed exact
    plan matching its durable claim. Verify both observations; a successful
    preflight still cannot be converted into a signed runtime witness here.
    """
    try:
        receipt = read_root_claim()
        pins = witness_pins(receipt)
        need(digest(plan) == pins["topology-sha256"])
        def continuity(snapshot):
            # Bind actual process incarnation and endpoint IDs, not merely a
            # static plan digest; conservative refusal on any inventory drift.
            return digest(sorted(({"id": c["Id"], "running": c["State"]["Running"],
                                   "pid": c["State"]["Pid"], "started": c["State"]["StartedAt"],
                                   "finished": c["State"]["FinishedAt"], "restarts": c["RestartCount"],
                                   "networks": sorted((n["NetworkID"], n["EndpointID"])
                                                      for n in c["NetworkSettings"]["Networks"].values())}
                                  for c in snapshot["containers"]), key=lambda x: x["id"]))
        first_snapshot = collect_local_inventory(plan)
        first = verify_topology(plan, receipt, first_snapshot, phase)
        second_snapshot = collect_local_inventory(plan)
        second = verify_topology(plan, receipt, second_snapshot, phase)
        witness = continuity(first_snapshot)
        need(first == second and witness == continuity(second_snapshot) and read_root_claim() == receipt)
        return dict(first, observed_twice=True, continuity_sha256=witness)
    except (ClaimRefused, OSError, TypeError, ValueError, KeyError, AttributeError):
        raise TopologyRefused("physical_topology_refused") from None
