"""Test-only signed admission of a committed predecessor for V1 installation.

Verifies the retained first-origin anchor and the prior commit independently.
All stage/apply/observe/restore methods and commit writer remain inherited V1.
"""
import os
from pathlib import Path
import re
import sys

UPDATER=Path("/usr/local/lib/odisseu-a6-test-successor")
PACKAGE=Path("/usr/local/lib/odisseu-a6-test-origin-supervisor")
sys.path[:0]=[str(UPDATER),str(PACKAGE)]
import environment_acceptance as a
import protected_test_successor_admission as admission
import protected_test_successor_systemd as live
import protected_test_update_transaction as driver
import test_origin_isolation as isolation
from same_node_dispatcher import Book

DOMAIN=b"odisseu/a6/test-v1-committed-predecessor/v1\n"
EXEC_DOMAIN=b"odisseu/a6/test-v1-committed-predecessor-program/v1\n"
KEYS={"kind","environment","environmentId","journalSha256","programSha256",
      "historicalGenesisSha256","priorTransaction","priorReviewSha256",
      "freshTransaction","freshReviewSha256","terminalObservationSha256"}
TERMINAL=b"odisseu/a6/test-bootstrap-exited-43-observation/v1\n"


class ReviewedPredecessor(live.SystemdSuccessor):
    def bind(self,proof,book,authraw,authsig,prior_raw,prior_sig,original,terminal):
        self.proof,self.book=proof,book
        self.authraw,self.authsig=authraw,authsig
        self.prior_raw,self.prior_sig=prior_raw,prior_sig
        self.original,self.terminal=original,terminal

    def check_binding(self,record):
        a.need(self.book.locked and os.geteuid()==os.getegid()==0 and record==self.record
            and Path("/proc/1/comm").read_text().strip()=="systemd",
            "test-v1-predecessor-outside-locked-admission")
        isolation.require_no_legacy()
        _,_,host,_=a.enrollment()
        a.need(a.sha(a.enc(host))==self.ident and a.private(live.BASE/"attempt.json")==self.journal and
            a.private(self.folder/"review.json")==self.raw and
            a.private(self.folder/"review.sig",128)==self.signature and
            a.private(self.folder/"predecessor.json")==self.authraw and
            a.private(self.folder/"predecessor.sig",128)==self.authsig and
            all(a.sha(a.private(a.ROOT/n))==h for n,h in self.r["stableBase"].items()) and
            self._no_running(),"test-v1-predecessor-live-binding-divergent")
        p=self.proof
        current=a.private(live.BASE/"genesis-complete.json")
        a.need(current==self.original and a.sha(current)==p["historicalGenesisSha256"],
            "test-v1-historical-genesis-marker-drift")
        previous=self.folder.parent/p["priorTransaction"]
        a.need(a.private(previous/"review.json")==self.prior_raw and
            a.private(previous/"review.sig",128)==self.prior_sig,
            "test-v1-committed-review-drift")
        prior=admission.read_review(self.prior_raw,self.prior_sig,self.issuer,self.ident,self.journal)
        rec=admission.transaction_record(prior,self.prior_raw)
        prefix="candidate-update."+p["priorTransaction"]
        a.need(prior["commitRequested"] is True and prior["candidate"]==self.r["base"] and
            prior["candidateGeneration"]==self.r["baseGeneration"] and
            self.book.get(prefix+".committed")=={"intentSha256":a.sha(a.enc({"record":rec,"commitRequested":True}))} and
            all(self.book.get(prefix+"."+x) is None for x in ("failed","restore-reserved","restored")),
            "test-v1-committed-predecessor-not-authentic")
        obs=a.obj(self.terminal)
        cur,cur_raw,cur_path=prior,self.prior_raw,previous
        for _ in range(12):
            if cur["baseGeneration"]==obs["generation"]: break
            proof_raw=a.private(cur_path/"predecessor.json")
            a.verify_signature(DOMAIN+proof_raw,a.private(cur_path/"predecessor.sig",128),self.issuer)
            chain=a.obj(proof_raw)
            a.need(admission.hex64(chain["priorTransaction"]) and chain["freshReviewSha256"]==a.sha(cur_raw)
              and chain["terminalObservationSha256"]==a.sha(self.terminal)
              and chain["historicalGenesisSha256"]==a.sha(self.original),"test-v1-historical-proof-divergent")
            ancestor=cur_path.parent/chain["priorTransaction"]
            ancestor_raw=a.private(ancestor/"review.json")
            ar=admission.read_review(ancestor_raw,a.private(ancestor/"review.sig",128),self.issuer,self.ident,self.journal)
            intent={"record":admission.transaction_record(ar,ancestor_raw),"commitRequested":True}
            mark="candidate-update."+ar["transaction"]
            a.need(chain["priorReviewSha256"]==a.sha(ancestor_raw) and ar["candidateGeneration"]==cur["baseGeneration"]
              and ar["candidate"]==cur["base"] and ar["commitRequested"] is True
              and self.book.get(mark+".committed")=={"intentSha256":a.sha(a.enc(intent))}
              and all(self.book.get(mark+"."+k) is None for k in ("failed","restore-reserved","restored")),
              "test-v1-historical-ancestor-divergent")
            cur,cur_raw,cur_path=ar,ancestor_raw,ancestor
        else: raise ValueError("test-v1-historical-depth")
        path=live.BASE/"failed-bootstrap-observations"/(obs["attempt"]+".json")
        a.need(a.private(path)==self.terminal and obs["objectId"]==a.obj(self.journal)["objectId"] and
            obs["generation"]==cur["baseGeneration"] and obs["descriptorSent"] is False and
            obs["noReplay"] is True and obs["restartAuthorized"] is False,
            "test-v1-terminal-observation-drift")
        return True


def run(tid):
    a.need(admission.hex64(tid) and os.geteuid()==os.getegid()==0 and
        Path("/proc/1/comm").read_text().strip()=="systemd","test-v1-predecessor-isolated-systemd-only")
    isolation.require_no_legacy()
    _,_,host,_=a.enrollment()
    ident=a.sha(a.enc(host))
    j=a.private(live.BASE/"attempt.json")
    issuer=a.private(a.AUTH/"issuer.pub",4096)
    a.need(a.sha(issuer)==a.obj(a.private(a.AUTH/"trust.json"))["issuerPublicSha256"],
        "test-v1-predecessor-issuer-divergent")
    code=a.private(Path(__file__).resolve())
    a.verify_signature(EXEC_DOMAIN+code,a.private(Path(__file__).resolve().with_suffix(".sig"),128),issuer)
    folder=a.ROOT/"registered-update-inputs"/tid
    for p in (folder,folder.parent):
        a.private_dir(p)
    raw,sig=a.private(folder/"review.json"),a.private(folder/"review.sig",128)
    review=admission.read_review(raw,sig,issuer,ident,j)
    a.need(review["commitRequested"] is True and review["transaction"]==tid and
        {p.name for p in UPDATER.iterdir()}==admission.UPDATER and
        all(a.sha(a.private(UPDATER/n))==h for n,h in review["updater"].items()),
        "test-v1-predecessor-updater-or-mode-divergent")
    ar,asig=a.private(folder/"predecessor.json"),a.private(folder/"predecessor.sig",128)
    a.verify_signature(DOMAIN+ar,asig,issuer)
    p=a.obj(ar)
    a.need(a.enc(p)==ar and p.keys()==KEYS and p["kind"]=="TEST_V1_COMMITTED_PREDECESSOR_V1"
        and p["environment"]=="test" and all(admission.hex64(p[k]) for k in KEYS-{"kind","environment"})
        and (p["environmentId"],p["journalSha256"],p["programSha256"],p["freshTransaction"],p["freshReviewSha256"])==
          (ident,a.sha(j),a.sha(code),tid,a.sha(raw)) and p["priorTransaction"]!=tid,
        "test-v1-predecessor-detached-review-divergent")
    history=a.private(live.BASE/"genesis-complete.json")
    a.need(a.sha(history)==p["historicalGenesisSha256"],"test-v1-genesis-anchor-divergent")
    previous=folder.parent/p["priorTransaction"]
    pr,ps=a.private(previous/"review.json"),a.private(previous/"review.sig",128)
    a.need(a.sha(pr)==p["priorReviewSha256"],"test-v1-predecessor-review-pin-divergent")
    termfiles=list((live.BASE/"failed-bootstrap-observations").glob("*.json"))
    a.need(len(termfiles)==1,"test-v1-terminal-observation-ambiguous")
    term=a.private(termfiles[0])
    a.verify_signature(TERMINAL+term,a.private(termfiles[0].with_suffix(".sig"),128),issuer)
    a.need(a.sha(term)==p["terminalObservationSha256"] and a.obj(term)["exitCode"]==43,
        "test-v1-terminal-observation-not-authenticated")
    book=Book(live.BASE/"registered-update-book")
    adapter=ReviewedPredecessor(folder,raw,sig,issuer,ident,j,review)
    adapter.bind(p,book,ar,asig,pr,ps,history,term)
    return driver.run_update(book,adapter,adapter.record,commit=True)


if __name__=="__main__":
    if len(sys.argv)!=2:
        raise SystemExit("test-v1-committed-predecessor-arguments")
    try:
        print(run(sys.argv[1]))
    except (ValueError,KeyError,TypeError,OSError,RuntimeError) as e:
        import sys
        reason=str(e)
        print(reason if re.fullmatch("test-[a-z0-9-]{1,95}",reason) else "test-v1-predecessor-refused",
              file=sys.stderr)
        raise SystemExit(2)
