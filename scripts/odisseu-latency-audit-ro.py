#!/usr/bin/env python3
"""Bounded A6 host/containers/sanitized loopback diagnostics, with no writes."""
import argparse
import datetime
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

CONTAINERS = {"node": "odisseu-a6-node", "jvm": "odisseu-a6-jvm"}
PROC = pathlib.Path("/proc")
CGROOT = pathlib.Path("/sys/fs/cgroup")
ENV_FLAGS = (
    ("performance_metrics", False),
    ("resource_metrics", True),
)
MEM_FIELDS = {
    "MemTotal": "total_bytes", "MemAvailable": "available_bytes",
    "SwapTotal": "swap_total_bytes", "SwapFree": "swap_free_bytes",
}
VM_COUNTERS = ("pswpin", "pswpout", "oom_kill", "pgmajfault")
CG_FIELDS = {
    "cpu.stat": ("usage_usec", "throttled_usec", "nr_periods", "nr_throttled"),
    "memory.events": ("high", "max", "oom", "oom_kill"),
    "memory.stat": ("anon", "file", "pgmajfault"),
}
HOST_COUNTERS = ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
COMMIT = re.compile(r"[0-9a-f]{7,64}\Z")
STATUSES = {"healthy", "unhealthy", "starting", "running", "paused", "exited", "created",
            "dead", "restarting", "removing"}
JSON_MAX = 128 * 1024

# The existing Node health server is inside its container. No user-defined URLs,
# tokens, shell expansions, log access, or writes are used by this probe.
NODE_GET = r"""
const http = require('node:http');
const fields = (data, keys) => Object.fromEntries(keys.map(k =>
  [k, typeof data?.[k] === 'number' && Number.isFinite(data[k]) && data[k] >= 0 ? data[k] : null]));
function get(path, project) {
  return new Promise(resolve => {
    const request = http.get({host:'127.0.0.1',port:3001,path,timeout:2000}, res => {
      let size = 0; const chunks = [];
      res.on('data', chunk => {
        size += chunk.length;
        if (size > 120 * 1024) request.destroy();
        else chunks.push(chunk);
      });
      res.on('end', () => {
        try { resolve(project(JSON.parse(Buffer.concat(chunks)))); }
        catch { resolve(null); }
      });
      res.on('error', () => resolve(null));
      res.on('aborted', () => resolve(null));
    });
    request.on('timeout', () => request.destroy());
    request.on('error', () => resolve(null));
    request.on('close', () => resolve(null));
  });
}
function diagnostics(data) {
  const sample = data?.recursos;
  return {
    operacoes: Array.isArray(data?.operacoes)
      ? data.operacoes.map(v => fields(v, ['total_ms'])) : null,
    recursos: sample && {
      ...fields(sample, ['interval_ms','window_ms','collection_ms']),
      timestamp: typeof sample.timestamp === 'string' &&
        /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z$/.test(sample.timestamp)
        ? sample.timestamp : null,
      node: fields(sample.node, ['rss_bytes','heap_used_bytes','heap_total_bytes',
        'external_bytes','array_buffers_bytes','cpu_percent']),
      chromium: fields(sample.chromium, ['process_count','rss_bytes','cpu_percent','rss_measured_processes']),
      event_loop: fields(sample.event_loop, ['p50_ms','p95_ms','p99_ms','max_ms',
        'lag_p95_ms','samples','resolution_ms']),
      command_latency: fields(sample.command_latency, ['count','mean_ms','max_ms']),
    }
  };
}
function health(data) {
  const pickBoolean = key => typeof data?.[key] === 'boolean' ? data[key] : null;
  const whatsapp = ['READY','ERROR','STARTING','QR','DISABLED','AUTHENTICATED','DISCONNECTED','AUTH_FAILURE'];
  return {
    ok: pickBoolean('ok'), chromium: pickBoolean('chromium'),
    status: ['ok','degraded'].includes(data?.status) ? data.status : null,
    whatsapp: whatsapp.includes(data?.whatsapp) ? data.whatsapp : null
  };
}
const perf = process.env.PERFORMANCE_METRICS;
const resources = process.env.ODISSEU_RESOURCE_METRICS_ENABLED;
const flags = [
  perf === undefined || perf === '' ? null : perf.trim().toLowerCase() === 'true',
  resources === undefined || resources === '' ? null : resources.toLowerCase() === 'true'
];
Promise.all([get('/diagnostics', diagnostics), get('/health', health), get('/jvm-health', health)])
  .then(([diagnostics, node, jvm]) => process.stdout.write(JSON.stringify({
    flags, dotenvPresent: require('node:fs').existsSync('.env'), diagnostics, health: {node, jvm}
  })));
"""


def read(path, limit=256 * 1024):
    try:
        with path.open(encoding="ascii") as src:
            value = src.read(limit + 1)
            return value if len(value) <= limit else ""
    except (OSError, UnicodeError):
        return ""


def nonnegative(x):
    if type(x) is int and x >= 0:
        return x
    if type(x) is float and math.isfinite(x) and x >= 0:
        return x
    return None


def integers(body, fields, scale=1):
    values = dict(match.groups() for match in
                  re.finditer(r"^([A-Za-z0-9_]+):?\s+(\d+)(?:[ \t]+kB)?$", body, re.M))
    return {name: int(values[name]) * scale if name in values else None for name in fields}


def number_fields(raw, fields):
    raw = raw if isinstance(raw, dict) else {}
    return {key: nonnegative(raw.get(key)) for key in fields}


def differences(now, prior):
    return {field: value - prior[field] if isinstance(value, int)
            and isinstance(prior.get(field), int) and value >= prior[field] else None
            for field, value in now.items()}


def cpu_state():
    line = read(PROC / "stat").splitlines()[:1]
    if not line:
        return {}
    tokens = line[0].split()
    if tokens[:1] != ["cpu"] or len(tokens) < 9 or not all(t.isdigit() for t in tokens[1:9]):
        return {}
    return dict(zip(HOST_COUNTERS, map(int, tokens[1:9])))


def host_counters():
    return {"cpu": cpu_state(), "vm": integers(read(PROC / "vmstat"), VM_COUNTERS)}


def fs_space(path):
    try:
        info = os.statvfs(path)
        unit = info.f_frsize
        return {"bytes_total": info.f_blocks * unit, "bytes_available": info.f_bavail * unit,
                "inodes_total": info.f_files, "inodes_free": info.f_favail}
    except OSError:
        return None


def docker(*args, timeout=3):
    # Standard stderr may include host paths/addresses; it is never exported.
    try:
        run = subprocess.run(["docker", *args], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=timeout, check=False)
        if run.returncode == 0 and len(run.stdout) <= JSON_MAX:
            return run.stdout.decode("ascii").strip()
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        pass
    return None


def parsed(raw, typ):
    try:
        result = json.loads(raw) if raw else None
        return result if isinstance(result, typ) else None
    except (ValueError, RecursionError):
        return None


def safe_match(raw, pattern):
    return raw if isinstance(raw, str) and pattern.fullmatch(raw) else None


def node_flags(raw, dotenv_present):
    if not isinstance(raw, list) or len(raw) != len(ENV_FLAGS) or any(v is not None and
                                                                     type(v) is not bool for v in raw):
        return None
    state = {}
    for (alias, default), value in zip(ENV_FLAGS, raw):
        unknown = value is None and dotenv_present is not False
        state[alias] = {"effective": None if unknown else (default if value is None else value),
                        "source": "dotenv_not_read" if unknown else
                                  ("application_default" if value is None else "container_env")}
    flags = [v["effective"] for v in state.values()]
    state["resource_collector_expected"] = (False if False in flags else
                                            None if None in flags else True)
    return state


INSPECT = ('{"imageId":{{json .Image}},"revision":{{json (index .Config.Labels '
           '"org.opencontainers.image.revision")}},"pid":{{json .State.Pid}},'
           '"status":{{json .State.Status}},"restartCount":{{json .RestartCount}},'
           '"oomKilled":{{json .State.OOMKilled}},'
           '"health":{{if .State.Health}}{{json .State.Health.Status}}{{else}}null{{end}},'
           '"limits":{{with .HostConfig}}{"memoryBytes":{{json .Memory}},'
           '"memorySwapBytes":{{json .MemorySwap}},"nanoCpus":{{json .NanoCpus}},'
           '"cpuQuota":{{json .CpuQuota}},"cpuPeriod":{{json .CpuPeriod}},'
           '"pidsLimit":{{json .PidsLimit}}}{{end}}}')


def cgroup_path(pid):
    if type(pid) is not int or pid <= 0 or not (CGROOT / "cgroup.controllers").is_file():
        return None
    for line in read(PROC / str(pid) / "cgroup").splitlines():
        if line.startswith("0::/"):
            root = CGROOT.resolve()
            path = (root / line[4:]).resolve()
            if path.is_relative_to(root) and path.is_dir():
                # A host with private PID/cgroup namespaces can resolve "/" to
                # the wrong group; only allow a specific container leaf.
                return path if path != root else None
    return None


def scalar(path):
    s = read(path, limit=64).strip()
    return int(s) if s.isdigit() else ("max" if s == "max" else None)


def container_sample(role, prior, image_digests):
    name = CONTAINERS[role]
    raw = parsed(docker("inspect", "--type", "container", "--format", INSPECT, name), dict)
    if raw is None:
        return {"available": False}, {}
    opts = raw["limits"] if isinstance(raw.get("limits"), dict) else {}
    limited = {key: opts.get(key) if type(opts.get(key)) is int else None for key in
               ("memoryBytes", "memorySwapBytes", "nanoCpus", "cpuQuota", "cpuPeriod", "pidsLimit")}
    image = safe_match(raw.get("imageId"), DIGEST)
    restart_count = nonnegative(raw.get("restartCount"))
    if image and image not in image_digests:
        repos = parsed(docker("image", "inspect", "--format", "{{json .RepoDigests}}", image), list)
        image_digests[image] = (sorted({digest for item in repos if isinstance(item, str)
                                        for digest in [item.rpartition("@")[2]]
                                        if DIGEST.fullmatch(digest)}) if repos else None)
    snap = {"available": True, "image_id": image, "repo_digests": image_digests.get(image), "revision": safe_match(raw.get("revision"), COMMIT),
            "status": raw.get("status") if raw.get("status") in STATUSES else None,
            "health": raw.get("health") if raw.get("health") in {"healthy", "unhealthy", "starting"} else None,
            "restart_count": restart_count,
            "oom_killed": raw.get("oomKilled") if type(raw.get("oomKilled")) is bool else None,
            "docker_limits": limited}
    cgroup = cgroup_path(raw.get("pid"))
    if cgroup is None:
        snap["cgroup_v2"] = None
        counters = {}
    else:
        fields = {name: integers(read(cgroup / name), keys) for name, keys in CG_FIELDS.items()}
        identity = (raw.get("pid"), image, restart_count, str(cgroup))
        previous = prior.get("fields", {}) if identity == prior.get("identity") else {}
        snap["cgroup_v2"] = {"memory_current_bytes": scalar(cgroup / "memory.current"),
                              "memory_limit_bytes": scalar(cgroup / "memory.max"),
                              "swap_current_bytes": scalar(cgroup / "memory.swap.current"),
                              "swap_limit_bytes": scalar(cgroup / "memory.swap.max"),
                              "pids_current": scalar(cgroup / "pids.current"),
                              "counters": fields,
                              "deltas": {field: differences(value, previous.get(field, {}))
                                         for field, value in fields.items()}}
        counters = {"identity": identity, "fields": fields}
    return snap, counters


def node_diagnostics(raw):
    if not isinstance(raw, dict):
        return None
    runtime = raw.get("recursos")
    pending = raw.get("operacoes")
    result = {"pending": None, "resources": None}
    if isinstance(pending, list):
        ages = [p["total_ms"] for p in pending if isinstance(p, dict)
                and nonnegative(p.get("total_ms")) is not None]
        result["pending"] = {"count": len(pending), "max_age_ms": max(ages, default=None)}
    if isinstance(runtime, dict):
        schemas = {
            "node": ("rss_bytes", "heap_used_bytes", "heap_total_bytes", "external_bytes",
                     "array_buffers_bytes", "cpu_percent"),
            "chromium": ("process_count", "rss_bytes", "cpu_percent", "rss_measured_processes"),
            "event_loop": ("p50_ms", "p95_ms", "p99_ms", "max_ms", "lag_p95_ms", "samples", "resolution_ms"),
            "command_latency": ("count", "mean_ms", "max_ms"),
        }
        resources = number_fields(runtime, ("interval_ms", "window_ms", "collection_ms"))
        resources.update({key: number_fields(runtime.get(key), schema) for key, schema in schemas.items()})
        timestamp = runtime.get("timestamp")
        if isinstance(timestamp, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", timestamp):
            resources["measured_at"] = timestamp
        result["resources"] = resources
    return result


def sample(previous, seq, dry_host):
    now = time.monotonic()
    host_current = host_counters()
    cpu_deltas = differences(host_current["cpu"], previous.get("host", {}).get("cpu", {}))
    has_cpu = all(cpu_deltas.get(field) is not None for field in HOST_COUNTERS)
    total = sum(cpu_deltas.values()) if has_cpu else 0
    cpu_pct = {k: round(100 * v / total, 3) if total else None for k, v in cpu_deltas.items()}
    mem = integers(read(PROC / "meminfo"), MEM_FIELDS, scale=1024)
    root = "/"
    container_fields = {}
    counter_fields = {}
    config = None
    diagnostics = None
    image_digests = previous.get("image_digests", {})
    if not dry_host:
        for role in CONTAINERS:
            container_fields[role], counter_fields[role] = container_sample(
                role, previous.get("containers", {}).get(role, {}), image_digests)
        node_snap = container_fields["node"]
        if node_snap.get("status") == "running":
            probe = parsed(docker("exec", CONTAINERS["node"], "node", "-e", NODE_GET), dict)
            if probe is not None:
                config = node_flags(probe.get("flags"), probe.get("dotenvPresent"))
                diagnostics = {"diagnostics": node_diagnostics(probe.get("diagnostics")), "health": {}}
                health = probe.get("health")
                if isinstance(health, dict):
                    for service in ("node", "jvm"):
                        source = health.get(service)
                        if not isinstance(source, dict):
                            continue
                        result = {key: source[key] for key in ("ok", "chromium")
                                  if type(source.get(key)) is bool}
                        if source.get("status") in ("ok", "degraded"):
                            result["status"] = source["status"]
                        if source.get("whatsapp") in ("READY", "ERROR", "STARTING", "QR", "DISABLED",
                                                       "AUTHENTICATED", "DISCONNECTED", "AUTH_FAILURE"):
                            result["whatsapp"] = source["whatsapp"]
                        diagnostics["health"][service] = result
        root = previous.get("docker_root") or docker("info", "--format", "{{.DockerRootDir}}")
    evidence = {
        "sequence": seq, "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "elapsed_seconds": round(now - previous["start"], 3),
        "interval_seconds": round(now - previous["tick"], 3) if "tick" in previous else None,
        "host": {
            "threads": os.cpu_count(),
            "cpu_percent": cpu_pct,
            "memory": {k: mem[n] for n, k in MEM_FIELDS.items()},
            "vm_counters": host_current["vm"],
            "vm_deltas": differences(host_current["vm"], previous.get("host", {}).get("vm", {})),
            "disk_root": fs_space("/"),
            "disk_docker": fs_space(root) if root and root.startswith("/") and not dry_host else None,
        },
        "containers": container_fields, "node_flags": config, "loopback": diagnostics,
    }
    return evidence, {"host": host_current, "containers": counter_fields, "tick": now, "start": previous["start"],
                      "docker_root": root, "image_digests": image_digests}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=7, help="2–41 amostras (primeira estabelece deltas)")
    parser.add_argument("--interval", type=int, default=15, help="10–60 s entre amostras")
    parser.add_argument("--host-only", action="store_true", help="validação local sem Docker")
    args = parser.parse_args()
    if not (2 <= args.samples <= 41 and 10 <= args.interval <= 60
            and (args.samples - 1) * args.interval <= 1200):
        parser.error("use 2–41 amostras, intervalo 10–60 s, duração nominal de até 1200 s")
    if not args.host_only and shutil.which("docker") is None:
        print("Docker indisponível; use --host-only apenas para validar o coletor.", file=sys.stderr)
        return 2
    start = time.monotonic()
    prev = {"start": start}
    for seq in range(args.samples):
        if seq:
            time.sleep(max(0, prev["tick"] + args.interval - time.monotonic()))
        row, prev = sample(prev, seq, args.host_only)
        print(json.dumps(row, allow_nan=False, separators=(",", ":")), flush=True)
        if seq == 0 and not args.host_only and not any(x["available"] for x in row["containers"].values()):
            print("Containers A6 não observados; confirme nomes, execução na VM e acesso Docker.", file=sys.stderr)
            return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
