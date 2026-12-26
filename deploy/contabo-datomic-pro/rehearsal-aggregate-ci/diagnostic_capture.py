"""Code-only diagnostic prototype. No host entry point, no Docker launch by itself."""
from __future__ import annotations
import os
import selectors
import subprocess
import time
import re

LIMIT = 65536
# No raw error text. These exit statuses are reserved only for the fixed wrapper.
# A Clojure process may itself return these numbers; never attribute them as
# certain without a separately corroborated stage. Numeric exit is authoritative.
COMMAND = ('cp /app/deps.edn ./deps.edn || exit 81; '
           'command -v timeout >/dev/null 2>&1 || exit 82; '
           'timeout --signal=TERM --kill-after=1s 1s true >/dev/null 2>&1 || exit 83; '
           'command -v clojure >/dev/null 2>&1 || exit 84; '
           'exec timeout --signal=TERM --kill-after=10s 570s clojure "$@"')
CAPTURE_STATES = frozenset(("completed", "deadline", "overflow", "spawn-refused", "capture-refused"))
CHILD_STATES = frozenset(("created", "running", "exited", "dead", "absent", "unverified"))

def capture(argv, *, seconds=600, limit=LIMIT, line_observer=None):
    """Bounded attach stdout in RAM only; no persisted stderr/raw stdout.
    Killing the local CLI does NOT establish container stop. Caller must inspect
    exact container separately and let the one-shot supervisor clean its child.
    """
    if not (0 < seconds <= 600 and 0 < limit <= LIMIT):
        raise ValueError("capture-bounds")
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL,
                                env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LANG":"C.UTF-8"})
    except OSError:
        return {"capture":"spawn-refused","clientExit":None,"stdout":None}
    data=bytearray()
    deadline=time.monotonic()+seconds
    state="completed"
    complete_offset=0
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout,selectors.EVENT_READ)
            while sel.get_map():
                left=deadline-time.monotonic()
                if left <= 0:
                    state="deadline";break
                events=sel.select(left)
                if not events:
                    state="deadline";break
                piece=os.read(proc.stdout.fileno(), min(16384,limit+1-len(data)))
                if not piece:
                    sel.unregister(proc.stdout)
                else:
                    data.extend(piece)
                    if len(data)>limit:
                        state="overflow";break
                    if line_observer is not None:
                        # Only a complete bounded line is delivered. Callback
                        # receives no authority over the subprocess, and must
                        # persist only allowlisted schema, never raw bytes.
                        while True:
                            newline=data.find(b"\n",complete_offset)
                            if newline<0:break
                            line_observer(bytes(data[complete_offset:newline]))
                            complete_offset=newline+1
        if state=="completed":
            try:proc.wait(timeout=max(0.001,deadline-time.monotonic()))
            except subprocess.TimeoutExpired:state="deadline"
    except Exception:
        state="capture-refused"
    finally:
        try:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
        except (OSError,subprocess.TimeoutExpired):
            state="capture-refused"
        finally:
            proc.stdout.close()
    rc=proc.returncode
    if type(rc) is not int or not -255<=rc<=255:
        rc=None
    return {"capture":state,"clientExit":rc,
            "stdout":bytes(data) if state=="completed" else None}

def classify(captured, child, wait_code=None, *, identity_unverified=False):
    """Finite metadata, no error text or application rows.
    A matching nonzero exit is not successful aggregate; Docker/engine and
    process exits are distinct unless retained inspect + wait corroborate them.
    """
    if captured["capture"] not in CAPTURE_STATES:
        raise ValueError("capture-state")
    rc=captured["clientExit"]
    if rc is not None and (type(rc) is not int or not -255<=rc<=255):
        raise ValueError("client-exit")
    if identity_unverified:
        if child is not None or wait_code is not None:
            raise ValueError("unverified-identity")
        state="unverified";exit_code=None;oom=None;never=None
    elif child is None:
        state="absent";exit_code=None;oom=None;never=None
    else:
        state=child["status"];exit_code=child["exitCode"];oom=child["oomKilled"];never=child["neverStarted"]
        if state not in {"created","running","exited","dead"} or type(exit_code) is not int or not 0<=exit_code<=255 or type(oom) is not bool or type(never) is not bool:
            raise ValueError("child-state")
        if (state=="created") != never or (state in ("created","running") and oom):
            raise ValueError("child-state-consistency")
        if state=="running" or state=="created": exit_code=None
        if state!="exited" and wait_code is not None:
            raise ValueError("child-state-consistency")
    if wait_code is not None and (type(wait_code) is not int or not 0<=wait_code<=255):
        raise ValueError("wait-exit")
    reason="execution-unverified"
    if state=="exited" and exit_code is not None and wait_code==exit_code:
        if oom:reason="daemon-oom"
        elif captured["capture"]!="completed":reason="capture-"+captured["capture"]
        elif rc!=exit_code:reason="attach-exit-mismatch"
        elif exit_code==0:reason="process-completed"
        elif exit_code==124:reason="timeout-or-process-124"
        elif exit_code==137:reason="kill-or-process-137"
        elif exit_code in (81,82,83,84,125,126,127): reason="wrapper-or-process-"+str(exit_code)
        else:reason="process-nonzero"
    elif captured["capture"]!="completed": reason="capture-"+captured["capture"]
    elif state=="unverified":reason="child-identity-unverified"
    elif state=="absent":reason="retained-container-absent"
    elif state=="created" and never is True:reason="never-started"
    elif state=="exited":reason="daemon-wait-mismatch"
    elif state=="running":reason="child-still-running"
    elif state=="dead":reason="child-dead"
    return {"capture":captured["capture"],"clientExit":rc,"childState":state,
            "daemonExit":exit_code,"waitExit":wait_code,"oomKilled":oom,
            "neverStarted":never,"reason":reason}

def validate_metadata(data):
    """Strict persisted diagnostic schema revalidation with recomputed reason."""
    if type(data) is not dict or set(data)!={"capture","clientExit","childState","daemonExit",
       "waitExit","oomKilled","neverStarted","reason"}:
        raise ValueError("diagnostic-schema")
    state=data["childState"]
    if state not in CHILD_STATES:
        raise ValueError("child-state")
    child=None if state in ("absent","unverified") else {"status":state,"exitCode":data["daemonExit"] if data["daemonExit"] is not None else 0,
                                      "oomKilled":data["oomKilled"],"neverStarted":data["neverStarted"]}
    actual=classify({"capture":data["capture"],"clientExit":data["clientExit"]},child,data["waitExit"],identity_unverified=(state=="unverified"))
    if actual!=data:raise ValueError("diagnostic-mismatch")
    return actual

def wait_exit(raw):
    if type(raw) is not str or len(raw)>5 or re.fullmatch(r"[0-9]{1,3}\n?",raw) is None:
        return None
    value=int(raw)
    return value if 0<=value<=255 else None
