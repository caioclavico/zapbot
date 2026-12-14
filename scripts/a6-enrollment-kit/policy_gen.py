from pathlib import Path
import hashlib
verbs=("preflight","status","ensure","backup","post-v3-preflight","post-v3-backup","post-v3-audit",
       "post-v3-status","post-v3-live-gate","post-v3-gate-status","post-v3-provision-plan",
       "post-v3-auto-plan","post-v3-auto-plan-check")
cmd="/usr/local/libexec/odisseu-a6/a6-root-backup"
base=("Cmnd_Alias ODISSEU_A6_BACKUP = "+", ".join(cmd+" --"+v+" *" for v in verbs)
      +"\ncaioclavico ALL=(root) NOPASSWD: ODISSEU_A6_BACKUP\n").encode()
assert hashlib.sha256(base).hexdigest()=="ead22abc6cd282a4b958a4d8dc1bb5d81648ea94a6b1eed10fe102349d3249ef"
Path("kit/evidence/previous.sudoers").write_bytes(base)
Path("kit/guarded/operational.sudoers").write_bytes(base+(
    "Cmnd_Alias ODISSEU_A6_GUARDED_EXECUTE = "+cmd+" --guarded-reader-execute\n"
    "caioclavico ALL=(root) NOPASSWD: ODISSEU_A6_GUARDED_EXECUTE\n").encode())
