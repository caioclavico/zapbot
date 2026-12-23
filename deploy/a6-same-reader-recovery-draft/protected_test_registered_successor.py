"""Protected disposable-host update entry; no production mode or default path."""
import os
from pathlib import Path
import sys
import stat

# The protected test entry uses fixed, root-owned code roots. A direct
# execution from the staging inbox must not import caller-selected code.
_UPDATER=Path("/usr/local/lib/odisseu-a6-test-successor")
_BASE_CODE=Path("/usr/local/lib/odisseu-a6-test-origin-supervisor")
if __name__=="__main__":
    if os.geteuid()!=0 or Path(__file__).resolve(strict=True)!=_UPDATER/"protected_test_registered_successor.py":
        raise SystemExit("test-successor-entry-not-installed")
    for root in (_UPDATER,_BASE_CODE):
        for path in (root,*root.parents):
            info=path.lstat()
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022
                or path.resolve(strict=True)!=path):
                raise SystemExit("test-successor-entry-code-root-untrusted")
    sys.path[:0]=[str(_UPDATER),str(_BASE_CODE)]

import environment_acceptance as a
import protected_test_successor_admission as admission
import protected_test_successor_systemd as live
import protected_test_update_transaction as txn
from same_node_dispatcher import Book
import test_origin_isolation as isolate


def run(transaction,commit):
    a.need(os.geteuid()==os.getegid()==0 and admission.hex64(transaction) and type(commit) is bool and
           Path("/proc/1/comm").read_text().strip()=="systemd",
           "test-successor-entry-not-protected-systemd")
    isolate.require_no_legacy()
    _,_,host,_=a.enrollment()
    i=a.sha(a.enc(host))
    folder=a.ROOT/"registered-update-inputs"/transaction
    for directory in (folder,folder.parent):
        a.private_dir(directory)
    raw=a.private(folder/"review.json",262144)
    sig=a.private(folder/"review.sig",128)
    issuer=a.private(a.AUTH/"issuer.pub",4096)
    trust=a.obj(a.private(a.AUTH/"trust.json"))
    a.need(a.sha(issuer)==trust["issuerPublicSha256"],"test-successor-entry-issuer-divergent")
    journal=a.private(live.BASE/"attempt.json")
    r=admission.read_review(raw,sig,issuer,i,journal)
    updater=Path("/usr/local/lib/odisseu-a6-test-successor")
    a.need(r["transaction"]==transaction and r["commitRequested"] is commit and
           Path(__file__).resolve(strict=True)==updater/"protected_test_registered_successor.py",
           "test-successor-entry-mismatched-transaction-mode-or-package")
    live.measured.directory(updater,0o700)
    a.need({p.name for p in updater.iterdir()}==admission.UPDATER and all(
        a.sha(a.private(updater/name,2*1024*1024))==expected for name,expected in r["updater"].items()),
        "test-successor-entry-updater-package-not-enrolled")
    adapter=live.SystemdSuccessor(folder,raw,sig,issuer,i,journal,r)
    lock_root=live.BASE/"registered-update-book"
    a.private_dir(lock_root)
    return txn.run_update(Book(lock_root),adapter,adapter.record,commit=commit)


if __name__=="__main__":
    try:
        a.need(len(sys.argv)==3 and sys.argv[2] in {"verify-and-restore","keep-after-verify"},
               "test-successor-entry-arguments-refused")
        print(run(sys.argv[1],sys.argv[2]=="keep-after-verify"))
    except (ValueError,RuntimeError,OSError,KeyError):
        raise SystemExit("test-successor-entry-refused-or-unconfirmed")
