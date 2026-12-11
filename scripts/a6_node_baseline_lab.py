"""Rehearsal only: validate a return to the recorded Node baseline.

No Docker transport, live entry point, approval, or deploy access.
"""
from copy import deepcopy
import re

PREP = "sha256:18f55620e2755f767caa51d6fc745b243501795ed10cca98b3c590d570b86d8e"
HOTFIX = "sha256:2a8405955f58867255e94857fff4172dbaccbe4aafdeb6ad0096fc7d480d5813"
LIVE = "/odisseu-a6-node"
SAVED = "/odisseu-node-preparation-fallback"
SCOPE = {"/run/odisseu-announcement-scope",
         "/run/secrets/odisseu-announcement-scope.key"}
SCOPE_ENV = {"ODISSEU_LINK_SCOPE_KEY_FILE", "ODISSEU_LINK_SCOPE_SOCKET",
             "ODISSEU_LINK_SCOPE_SOURCE_PLAN_HASH", "ODISSEU_LINK_SCOPE_SOURCE_WINDOW"}
LABEL = "org.opencontainers.image.revision"


def need(value, code):
    if not value:
        raise ValueError(code)


def mount_map(row):
    result = {}
    for m in row["Mounts"]:
        target = m["Destination"]
        need(m["Type"] in {"bind", "volume"} and target not in result,
             "unsupported-mount")
        result[target] = m
    return result


def env_map(row):
    result = {}
    for item in row["Config"]["Env"]:
        name, delimiter, value = item.partition("=")
        need(delimiter and name and name not in result, "unsupported-environment")
        result[name] = value
    return result


def binds(row):
    result = {}
    for b in row["HostConfig"].get("Binds") or []:
        items = b.split(":")
        need(len(items) in (2, 3) and items[1] not in result, "unsupported-bind")
        result[items[1]] = b
    return result


def qualify(preparation, retained):
    p, r = preparation, retained
    need(re.fullmatch(r"[0-9a-f]{64}", p["Id"]) and
         re.fullmatch(r"[0-9a-f]{64}", r["Id"]) and p["Id"] != r["Id"],
         "container-identity")
    need(p["Name"] == LIVE and re.fullmatch(r"/odisseu-node-retained-[0-9a-f]{48}", r["Name"]),
         "container-name")
    need(p["Image"] == PREP and r["Image"] == HOTFIX, "image-role")
    need(p["Config"]["Labels"][LABEL] == "66463cfc49c9325526554bf04024244ceb0bccbf" and
         r["Config"]["Labels"][LABEL] == "13dc135ad76feba54673ad77c4dd57b08cc653c6",
         "image-revision")
    need(p["State"]["Running"] is True and p["State"]["Status"] == "running" and
         p["State"]["Health"]["Status"] == "healthy" and p["State"]["Pid"] > 0 and
         r["State"]["Running"] is False and r["State"]["Status"] == "exited" and
         r["State"]["Pid"] == 0, "container-state")
    for row in (p, r):
        host = row["HostConfig"]
        need(host["AutoRemove"] is False and host["RestartPolicy"]["Name"] == "no",
             "container-retention")
    pm, rm = mount_map(p), mount_map(r)
    need(set(pm) - set(rm) == SCOPE and set(pm) >= set(rm) and
         all(pm[k] == rm[k] for k in rm), "persistent-mount-drift")
    need(pm["/run/secrets/odisseu-announcement-scope.key"]["RW"] is False,
         "scope-key-permission")
    pe, re_ = env_map(p), env_map(r)
    need(set(pe) - set(re_) == SCOPE_ENV and set(pe) >= set(re_) and
         all(pe[k] == re_[k] for k in re_), "runtime-environment-drift")
    pb, rb = binds(p), binds(r)
    need(set(pb) - set(rb) == SCOPE and set(pb) >= set(rb) and
         all(pb[k] == rb[k] for k in rb), "bind-drift")
    for k in set(p["HostConfig"]) | set(r["HostConfig"]):
        if k != "Binds":
            need(p["HostConfig"].get(k) == r["HostConfig"].get(k), "host-config-drift")
    for k in set(p["Config"]) | set(r["Config"]):
        if k not in {"Env", "Image", "Labels"}:
            need(p["Config"].get(k) == r["Config"].get(k), "runtime-config-drift")
    allowed_labels = {LABEL, "io.odisseu.artifact.scope", "io.odisseu.node.base-revision"}
    need(all(p["Config"]["Labels"].get(k) == r["Config"]["Labels"].get(k)
             for k in (set(p["Config"]["Labels"]) | set(r["Config"]["Labels"])) - allowed_labels),
         "label-drift")
    return p["Id"], r["Id"]


class LabEngine:
    """The only engine allowed here; every change is to synthetic in-memory data."""
    def __init__(self, preparation, retained, failure=None):
        self.objects = {x["Id"]: deepcopy(x) for x in (preparation, retained)}
        self.queued = False
        self.failure = failure
        self.actions = []
        self.held = True

    def at(self, name):
        return next((x for x in self.objects.values() if x["Name"] == name), None)

    def act(self, op, ident, arg=None, recovering=False):
        need(self.held, "window-lock-lost")
        row = self.objects[ident]
        self.actions.append(op)
        if not recovering and self.failure == op + "-before":
            raise ValueError("injected-error")
        if op == "drain":
            need(row["State"]["Running"], "cannot-drain")
            self.queued = True
        elif op == "stop":
            row["State"].update(Running=False, Status="exited", Pid=0)
        elif op == "rename":
            need(self.at(arg) is None, "name-already-in-use")
            row["Name"] = arg
        elif op == "start":
            need(not any(x["State"]["Running"] for x in self.objects.values()), "multiple-node-writers")
            row["State"].update(Running=True, Status="running", Pid=1)
        elif op == "open":
            need(row["State"]["Running"], "node-not-running")
            self.queued = False
        else:
            raise ValueError("bad-lab-operation")
        if not recovering and self.failure == op + "-after":
            raise ValueError("injected-error")


def rehearse(engine):
    need(type(engine) is LabEngine and engine.held and engine.at(SAVED) is None, "lab-only")
    orig = engine.at(LIVE)
    other = next(x for x in engine.objects.values() if x is not orig)
    prep, hotfix = qualify(orig, other)
    retained_name = other["Name"]
    try:
        for op, ident, arg in (("drain", prep, None), ("stop", prep, None),
                               ("rename", prep, SAVED), ("rename", hotfix, LIVE),
                               ("start", hotfix, None), ("open", hotfix, None)):
            engine.act(op, ident, arg)
        return "hotfix-open"
    except ValueError:
        # Recover by container ID and observed state, not by retrying a request
        # whose response might have been lost.
        if other["State"]["Running"]:
            engine.act("stop", hotfix, recovering=True)
        if other["Name"] == LIVE:
            engine.act("rename", hotfix, retained_name, recovering=True)
        if orig["Name"] == SAVED:
            engine.act("rename", prep, LIVE, recovering=True)
        if not orig["State"]["Running"]:
            engine.act("start", prep, recovering=True)
        if engine.queued:
            engine.act("open", prep, recovering=True)
        return "preparation-recovered"
