"""Synthetic-only finite wire parser. No host or production constants."""
import json
import re
HEX = re.compile(r"[0-9a-f]{64}\Z")

class Refused(Exception):
    pass

def need(value, reason):
    if not value:
        raise Refused(reason)

def _read_aggregate(raw):
    """Exact finite wire contract; never return provider messages or values."""
    static = "rehearsal_aggregate_output_refused"
    need(type(raw) is str and 0 < len(raw) <= 64*1024, static)
    lines = raw.splitlines()
    need(bool(lines), static)
    def unique(pairs):
        value = {}
        for k, v in pairs:
            need(k not in value, static)
            value[k] = v
        return value
    value = json.loads(lines[-1], object_pairs_hook=unique)
    need(type(value) is dict, static)
    false_flags = {"sourceIdentityVerified", "indexEquivalenceVerified", "opaqueSemanticsVerified",
                   "exportAuthority", "releaseAuthority"}
    reasons = {"arguments", "schema-limit", "page-overflow", "immutable-db-drift", "bootstrap-range",
               "bootstrap-limit", "bootstrap-shape", "bootstrap-mismatch", "application-range",
               "provider-observation-error", "invalid-row", "schema-shape", "unsupported-schema-change",
               "unsupported-schema-feature", "unsupported-no-history", "unsupported-datom",
               "unsupported-native-duplicate", "transaction-shape", "transaction-identity",
               "transaction-instant", "transaction-size", "basis-drift", "incomplete-terminal-range",
               "page-limit", "page-order", "transaction-instant-order", "independent-page-drift",
               "index-page-limit", "index-page-overflow", "index-duplicate", "independent-index-drift",
               "history-count-drift", "connection", "resource-failure"}
    if value.get("status") == "refused":
        need(set(value) == {"status", "reason", "exportAuthority", "releaseAuthority"}
             and type(value["reason"]) is str and value["reason"] in reasons
             and value["exportAuthority"] is False and value["releaseAuthority"] is False, static)
        return value
    numbers = {"basis", "startT", "endT", "transactions", "nativeDatoms", "projectedHistoryCount",
               "duplicateControls", "canonicalBytes", "pages", "independentPages", "bootstrapBasis"}
    keys = {"status", "types", "opaque", "commitment", "indexes", "bootstrapCommitment", "bootstrapMatches"}
    def number(v): return type(v) is int and 0 <= v < 2**63
    def hash_ok(v): return type(v) is str and HEX.fullmatch(v) is not None
    need(value.get("status") == "aggregate-only" and set(value) == numbers | keys | false_flags
         and all(number(value[k]) for k in numbers) and all(value[k] is False for k in false_flags)
         and value["bootstrapMatches"] is True and hash_ok(value["commitment"]) and hash_ok(value["bootstrapCommitment"])
         and value["bootstrapBasis"] < value["startT"] <= value["endT"] == value["basis"]
         and 0 < value["transactions"] <= value["nativeDatoms"] and value["canonicalBytes"] > 0
         and 0 < value["pages"] <= value["transactions"]
         and 0 < value["independentPages"] <= value["transactions"]
         and 0 <= value["duplicateControls"] <= 1
         and value["nativeDatoms"] - value["projectedHistoryCount"] == value["duplicateControls"], static)
    types = value["types"]
    type_keys = {"db.type/ref", "db.type/long", "db.type/double", "db.type/string",
                 "db.type/keyword", "db.type/boolean", "db.type/instant", "db.type/uuid"}
    opaque = value["opaque"]
    opaque_keys = {"compressed", "structured", "numericCandidate", "unclassifiedString"}
    need(type(types) is dict and set(types) <= type_keys and all(number(v) and v > 0 for v in types.values())
         and sum(types.values()) == value["nativeDatoms"]
         and type(opaque) is dict and set(opaque) <= opaque_keys and all(number(v) and v > 0 for v in opaque.values())
         and sum(opaque.values()) == types.get("db.type/string", 0), static)
    indexes = value["indexes"]
    need(type(indexes) is dict and set(indexes) == {"current", "history", "historyCountMatches"}
         and indexes["historyCountMatches"] is True, static)
    for name in ("current", "history"):
        index = indexes[name]
        need(type(index) is dict and set(index) == {"count", "commitment", "pages", "independentPages"}
             and hash_ok(index["commitment"]) and all(number(index[k]) for k in ("count", "pages", "independentPages"))
             and index["pages"] > 0 and index["independentPages"] > 0, static)
    need(indexes["history"]["count"] == value["projectedHistoryCount"], static)
    return value

def _read_nested(r, raw):
    value=json.loads(raw,object_pairs_hook=lambda pairs: _unique_pairs(pairs))
    if type(value) is dict and value.get("reason") in ("schema-history-shape","schema-history-mismatch"):
        need(value=={"status":"refused","reason":value["reason"],"exportAuthority":False,"releaseAuthority":False},"dual_wire")
        return value
    return r._read_aggregate(raw)

def _unique_pairs(pairs):
    out={}
    for k,v in pairs:
        need(k not in out,"dual_wire");out[k]=v
    return out

def _wire(r, raw):
    """Parse only fixed catalog booleans and the installed finite aggregate parser."""
    need(type(raw) is str and 0 < len(raw) <= 65536, "dual_wire")
    lines = raw.splitlines()
    need(bool(lines), "dual_wire")
    def unique(pairs):
        out = {}
        for key, value in pairs:
            need(key not in out, "dual_wire")
            out[key] = value
        return out
    try:
        value = json.loads(lines[-1], object_pairs_hook=unique)
    except Exception:
        raise Refused("dual_wire") from None
    need(type(value) is dict
         and set(value) == {"status", "catalogExact", "databaseCount", "corePresent", "platformPresent",
                            "databases", "reason", "exportAuthority", "releaseAuthority"}
         and type(value["catalogExact"]) is bool and value["exportAuthority"] is False
         and value["releaseAuthority"] is False and value["status"] in
         ("aggregate-only", "partial-refused", "refused"), "dual_wire")
    status, exact, count, core, platform, dbs, reason = (value[k] for k in
        ("status", "catalogExact", "databaseCount", "corePresent", "platformPresent", "databases", "reason"))
    if not exact:
        need(status == "refused" and dbs is None and reason in ("catalog", "connection", "resource-failure"),
             "dual_wire")
        if reason == "catalog":
            need(type(count) is int and 0 <= count <= 4096 and type(core) is bool and type(platform) is bool
                 and int(core) + int(platform) <= count,
                 "dual_wire")
            # Even count two and both names can be refused if the catalog
            # changed while independently checking; no DBs may be reported.
        else:
            need(count is None and core is None and platform is None, "dual_wire")
        return value
    need(type(count) is int and count == 2 and core is True and platform is True
         and reason is None and type(dbs) is dict and set(dbs) == {"core", "platform"}, "dual_wire")
    for name in ("core","platform"):
        need(_read_nested(r,json.dumps(dbs[name], separators=(",", ":"))) == dbs[name], "dual_wire")
    both = all(dbs[name]["status"] == "aggregate-only" for name in ("core","platform"))
    need(status == ("aggregate-only" if both else "partial-refused"), "dual_wire")
    return value
