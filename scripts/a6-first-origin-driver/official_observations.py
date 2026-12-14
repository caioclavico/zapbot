"""Native candidate readers using the existing GitHub App and Docker authority.

These helpers are observation-only. In particular HOLD is never read from an
environment override or written by this module. An unknown signal is not a
positive receipt and is not a confirmed reason to restart anything.
"""
import re
from dataclasses import dataclass

CID=re.compile(r"[a-f0-9]{64}\Z")
DIG=re.compile(r"sha256:[a-f0-9]{64}\Z")
HOLD_COMMAND=("gh","api","repos/caioclavico/zapbot/actions/variables/ODISSEU_PRODUCTION_DEPLOY_HOLD","--jq",".value")
LIVE="/odisseu-a6-node"

def official_hold(runner=None):
    if runner is None:
        from a6_github_app import AppGhRunner, READ
        if tuple(READ)!=HOLD_COMMAND:
            raise ValueError("official-hold-command-mismatch")
        runner=AppGhRunner()
    reply=runner(list(HOLD_COMMAND))
    text=getattr(reply,"stdout",None)
    if getattr(reply,"returncode",None)!=0 or text not in ("true","true\n","false","false\n"):
        raise ValueError("official-hold-indeterminate")
    return text.rstrip("\n")=="true"

@dataclass(frozen=True)
class Binding:
    container_id:str
    image_id:str
    manifest:str

class OfficialRuntimeHealth:
    def __init__(self,*,api,bindings,scope_attest,verify_topology,hold=official_hold):
        if set(bindings)!={"reader","rollback"}:
            raise ValueError("official-health-role-set")
        for b in bindings.values():
            if type(b) is not Binding or not (CID.fullmatch(b.container_id) and
                   DIG.fullmatch(b.image_id) and DIG.fullmatch(b.manifest)):
                raise ValueError("official-health-role-pin")
        if bindings["reader"].container_id==bindings["rollback"].container_id or bindings["reader"].manifest==bindings["rollback"].manifest:
            raise ValueError("official-health-role-alias")
        self.api=api;self.bindings=dict(bindings);self.scope_attest=scope_attest
        self.verify_topology=verify_topology;self.hold=hold
    def _read(self,role,cid):
        b=self.bindings.get(role)
        if b is None or cid!=b.container_id or self.hold() is not True:
            raise ValueError("official-health-precondition")
        d=self.api.request("GET","/containers/"+cid+"/json")
        state=d["State"];host=d["HostConfig"];cfg=d["Config"]
        if ((d["Id"],d["Image"],d["Name"])!=(b.container_id,b.image_id,LIVE) or
            cfg.get("User")!="1000:1000" or host.get("Privileged") is not False or host.get("CapAdd")):
            raise ValueError("official-health-container-drift")
        if self.verify_topology(role,d,b) is not True or type(state.get("Running")) is not bool:
            raise ValueError("official-health-topology-drift")
        if state["Running"] is not True or type(state.get("Pid")) is not int or state["Pid"]<=1:
            raise ValueError("official-health-pid-indeterminate")
        status=state.get("Health",{}).get("Status")
        if status not in ("healthy","unhealthy","starting"):
            raise ValueError("official-health-status-indeterminate")
        return status,state["Pid"],state["StartedAt"]
    def __call__(self,role,cid):
        try:
            first=self._read(role,cid)
            if first[0]=="starting":
                return "unknown"
            if first[0]=="unhealthy":
                return "known-unhealthy" if self._read(role,cid)==first else "unknown"
            if role=="reader":
                # The adapter supplies the Unix dual-peer check for two authenticated
                # equal reads; do not return group identifiers or allow a stale PID.
                if self.scope_attest(cid,first[1]) is not True:
                    return "unknown"
            return "ready" if self._read(role,cid)==first else "unknown"
        except (OSError,KeyError,TypeError,ValueError,AttributeError):
            return "unknown"
