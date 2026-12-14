"""Fixed read-only Compute Engine identity, no hostname-file fallback."""
import hashlib
import http.client
import json

ENDPOINT="169.254.169.254"
PREFIX="/computeMetadata/v1/"
IDENTITY={
    "instance/name":"odisseu-core",
    "instance/id":"8264769050613851592",
    "instance/zone":"projects/320125207473/zones/us-central1-a",
    "project/numeric-project-id":"320125207473",
    "project/project-id":"project-e8cd7809-1145-4be9-b8d",
}

def digest(identity):
    return hashlib.sha256(json.dumps(identity,sort_keys=True,separators=(",",":")).encode("ascii")).hexdigest()

def read_one(key,connect=http.client.HTTPConnection):
    if key not in IDENTITY:
        raise ValueError("official-gce-metadata-field-refused")
    conn=connect(ENDPOINT,80,timeout=3)
    try:
        conn.request("GET",PREFIX+key,headers={"Metadata-Flavor":"Google","Connection":"close"})
        r=conn.getresponse()
        value=r.read(257)
        if r.status!=200 or r.getheader("Metadata-Flavor")!="Google" or not (0<len(value)<=256):
            raise ValueError("official-gce-metadata-unavailable")
        return value.decode("ascii")
    except (OSError,http.client.HTTPException,UnicodeError) as exc:
        raise ValueError("official-gce-metadata-unavailable") from exc
    finally:conn.close()

def verify(kernel_hostname,read=read_one):
    seen={k:read(k) for k in IDENTITY}
    if kernel_hostname!=IDENTITY["instance/name"] or seen!=IDENTITY:
        raise ValueError("official-gce-instance-identity-mismatch")
    return digest(seen)
