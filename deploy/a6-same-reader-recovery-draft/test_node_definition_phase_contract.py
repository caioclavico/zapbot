"""Candidate test-only phase normalization. Not a role or a start authorization."""
import re

TEST_NETWORK = "odisseu-a6-test-origin-network"
HEX = re.compile(r"[a-f0-9]{64}\Z")


def need(ok, code):
    if not ok:
        raise ValueError(code)


def projection(row, historical_projection, network_id, *, phase, cgroup_v2):
    """Normalize only the observed Moby transitions, retaining the network ID.

    A registering caller must obtain network_id from the authenticated Engine
    and freeze that identity in the enrollment review. Readers use the signed
    ID again and compare the digest of the entire resulting definition.
    """
    need(phase in {"enrolling","bound"} and cgroup_v2 is True and
         isinstance(network_id,str) and HEX.fullmatch(network_id),
         "test-phase-host-or-network-pin-missing")
    c=row["Config"]; h=historical_projection["HostConfig"]; ns=historical_projection["Networks"]
    oid=row["Id"]
    need(HEX.fullmatch(oid) and c["Hostname"]==oid[:12] and h["NetworkMode"]==TEST_NETWORK and
         set(ns)=={TEST_NETWORK} and historical_projection["Id"]==oid,
         "test-phase-hostname-or-network-scope-divergent")
    current=ns[TEST_NETWORK]
    need(set(current)=={"NetworkID","Aliases","IPAMConfig","Links","DriverOpts"} and
         "OomKillDisable" in h,"test-phase-schema-divergent")
    if phase=="enrolling":
        state=row["State"]
        need(state["Status"]=="created" and state["Pid"]==0 and not state["Running"] and
             state["StartedAt"]=="0001-01-01T00:00:00Z" and
             current["NetworkID"] in ("",network_id) and
             (current["Aliases"] is None or current["Aliases"]==[oid[:12]]) and
             (h["OomKillDisable"] is False or h["OomKillDisable"] is None),
             "test-phase-creation-configuration-divergent")
    else:
        need(current["NetworkID"]==network_id and current["Aliases"]==[oid[:12]] and
             h["OomKillDisable"] is None,
             "test-phase-bound-network-or-oom-divergent")
    return historical_projection | {
        "HostConfig":h|{"OomKillDisable":None},
        "Networks":{TEST_NETWORK:current|{"NetworkID":network_id,"Aliases":[oid[:12]]}},
    }
