"""Compare native authenticated WhatsApp witnesses, not group digest aliases."""
import re
import environment_acceptance as a
from same_node_lifecycle_observer import stamp

PROFILE={"dev","inode"}
FACT={"environment","environmentId","generation","originJournalSha256","attempt","objectId",
      "definitionSha256","boot","scopeSession","nodeStart","nodePid","procBirth",
      "profile","account","readId","authenticated"}


def _valid(w):
    return type(w) is dict and set(w)==FACT and w["environment"]=="test" and w["authenticated"] is True and \
        all(type(w[k]) is str and a.HEX.fullmatch(w[k]) for k in ("environmentId","generation",
            "originJournalSha256","attempt","objectId","definitionSha256","scopeSession","readId")) and \
        type(w["nodePid"]) is int and w["nodePid"]>1 and type(w["procBirth"]) is str and w["procBirth"].isdigit() and \
        type(w["profile"]) is dict and w["profile"].keys()==PROFILE and all(type(v) is int and v>0 for v in w["profile"].values()) and \
        type(w["account"]) is dict and set(w["account"])=={"sessionSha256","pairingRequired","connected"} and \
        type(w["account"]["pairingRequired"]) is bool and w["account"]["connected"] is True and \
        type(w["account"]["sessionSha256"]) is str and a.HEX.fullmatch(w["account"]["sessionSha256"])


def compare_authenticated(baseline, post, started):
    # The host must supply these from protected readback, with credentials and
    # fresh challenge already validated. This comparator never authenticates a
    # caller's JSON or emits a success receipt.
    a.need(_valid(baseline) and _valid(post), "test-wa-session-observation-invalid")
    keys=("environment","environmentId","generation","originJournalSha256","boot","attempt",
          "objectId","definitionSha256","profile")
    a.need(all(baseline[k]==post[k] for k in keys) and
           baseline["account"]["sessionSha256"]==post["account"]["sessionSha256"] and
           post["account"]["pairingRequired"] is False and
           baseline["scopeSession"]!=post["scopeSession"] and baseline["readId"]!=post["readId"] and
           baseline["procBirth"]!=post["procBirth"] and
           all(post[k]==started[v] for k,v in (("attempt","attempt"),("objectId","objectId"),
                  ("nodeStart","startedAt"),("nodePid","pid"),("procBirth","procBirth"))) and
           stamp(post["nodeStart"])>stamp(baseline["nodeStart"]), "test-wa-session-continuity-divergent")
    return True
