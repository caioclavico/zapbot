"""Strict root entry; installs no service and has no alternate or mock transport."""
import json
import re
import sys

from same_object_enrollment import require, wire

MAX = 8192
NONCE = re.compile(r"[0-9a-f]{64}\Z")
SIGNATURE = re.compile(r"[0-9a-f]{128}\Z")

def parse(raw):
    require(type(raw) is bytes and len(raw)<=MAX,"same-node-entry-request-size")
    request=json.loads(raw)
    require(type(request) is dict and wire(request)==raw and request.get("verb") in ("admit","continue"),
            "same-node-entry-request-shape")
    common={"verb","attempt"}
    require(isinstance(request["attempt"],str) and NONCE.fullmatch(request["attempt"]),
            "same-node-entry-attempt")
    if request["verb"]=="admit":
        require(set(request)==common|{"nonce","issuedAt","expiresAt","signature"} and
                isinstance(request["nonce"],str) and NONCE.fullmatch(request["nonce"]) and
                isinstance(request["signature"],str) and SIGNATURE.fullmatch(request["signature"]) and
                type(request["issuedAt"]) is int and type(request["expiresAt"]) is int,
                "same-node-entry-admission-shape")
    else:
        require(set(request)==common,"same-node-entry-continuation-shape")
    return request

def execute(raw, binding):
    r=parse(raw)
    # The sealed binding owns the lock and independently loads the enrolled
    # generation and attempt. No caller-supplied target, scope, path, or action.
    with binding.lock():
        lane=binding.admission(r["attempt"])
        require(lane.e.attempt==r["attempt"],"same-node-entry-enrollment-mismatch")
        if r["verb"]=="admit":
            lane.register(nonce=r["nonce"],issued=r["issuedAt"],expires=r["expiresAt"],
                          signature=bytes.fromhex(r["signature"]))
        else:
            lane.active()
        result=binding.recover(lane)
        require(result in ("completed","pending"),"same-node-entry-unknown-result")
        return result

def cli(incoming):
    try:
        from same_node_runtime_binding import load
        result=execute(sys.stdin.buffer.read(MAX+1),load(incoming))
        print(json.dumps({"result":result},separators=(",",":")))
        return 0 if result=="completed" else 2
    except (ValueError,RuntimeError,KeyError,TypeError,OSError,ImportError):
        print("same_node_protected_entry_refused",file=sys.stderr)
        return 2
