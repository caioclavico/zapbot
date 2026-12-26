"""Finite preliminary per-bank stage receipts. No source or operation entry."""
import json
PREFIX=b"A6_DUAL_STAGE_V2 "
FILES={"core":"core-preliminary.json","platform":"platform-preliminary.json"}
ORDER=("core","platform")
def check(value):
    if not value:raise ValueError("bank-stage-refused")

def _unique(pairs):
    out={}
    for key,value in pairs:
        check(key not in out);out[key]=value
    return out

def parse(line, nested):
    check(type(line) is bytes and 0<len(line)<=32768 and line.startswith(PREFIX))
    data=json.loads(line[len(PREFIX):].decode("utf-8","strict"),object_pairs_hook=_unique)
    check(type(data) is dict and set(data)=={"kind","bank","catalogExact","databaseCount",
         "corePresent","platformPresent","aggregate","preliminary","exportAuthority","releaseAuthority"})
    check(data["kind"]=="bank-preliminary" and data["bank"] in ORDER
          and type(data["databaseCount"]) is int and data["databaseCount"]==2
          and data["catalogExact"] is data["corePresent"] is data["platformPresent"] is data["preliminary"] is True
          and data["exportAuthority"] is data["releaseAuthority"] is False)
    check(nested(json.dumps(data["aggregate"],separators=(",",":")))==data["aggregate"])
    return data

def checked_record(r,claim,child,stage):
    return {"kind":"dual-bank-preliminary-receipt-v2","claimSha256":r.digest(claim),
            "childSha256":r.digest(child),"observation":stage,"finalProof":False,**r.NO_AUTHORITY}

def observer(r,book,claim,child,stable,nested):
    """Preliminary only. Unknown startup lines ignored; invalid stage markers
    refuse. Callback invoked synchronously during bounded stdout capture.
    """
    seen=[]
    def on_line(line):
        if not line.startswith(PREFIX):return
        stage=parse(line,nested)
        bank=stage["bank"]
        check(len(seen)<2 and bank==ORDER[len(seen)] and stable())
        key=FILES[bank]
        check(book.read(key) is None)
        receipt=checked_record(r,claim,child,stage)
        book.seal(key,receipt)
        check(book.read(key)==receipt and stable())
        seen.append(bank)
    return on_line

def read(r,book,claim,child,nested):
    records={}
    for bank in ORDER:
        raw=book.read(FILES[bank])
        if raw is None:continue
        if bank=="platform":check("core" in records)
        check(type(raw) is dict)
        obs=raw.get("observation")
        stage=parse(PREFIX+json.dumps(obs,separators=(",",":")).encode(),nested)
        check(stage["bank"]==bank and raw==checked_record(r,claim,child,stage))
        records[bank]=raw
    return records

def verify_final(r,stages,final):
    # All aggregate-only claims require matching independently sealed stage
    # results. A final immutable/catalog refusal may supersede preliminaries,
    # but never promotes an earlier observation to a final proof.
    if final["status"] in ("aggregate-only","partial-refused"):
        check(set(stages)==set(ORDER))
        for bank in ORDER:
            candidate=final["databases"][bank]
            if candidate["status"]=="aggregate-only":
                check(stages[bank]["observation"]["aggregate"]==candidate)
            elif candidate!=stages[bank]["observation"]["aggregate"]:
                # Final immutable recheck can downgrade a previously captured
                # result, never substitute a new successful observation.
                check(candidate.get("reason") in ("immutable-db-drift","connection","resource-failure"))
    return {bank:r.digest(record) for bank,record in stages.items()}
