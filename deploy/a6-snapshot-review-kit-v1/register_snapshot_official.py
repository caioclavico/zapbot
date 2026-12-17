"""Prepare the exact official snapshot-review stage; never activate it."""
import hashlib,json,os,sys,subprocess
from pathlib import Path
work=Path(__file__).resolve(strict=True).parent
assert os.geteuid()==0 and len(sys.argv)==2 and work.parent==Path("/var/lib/odisseu-a6") and work.name.startswith(".snapshot-review-stage-")
assert (work.stat().st_uid,work.stat().st_mode&0o777)==(0,0o700)
sys.path.insert(0,str(work))
from permissions_host import Install,PathSet,seal,get,put,fsync,req,UNIT,protected_scene
from registrar_candidato import register,NAMES
from catalog_post_activation import _shape

raw_intent=get(work/"registration-intent.json",0o600)
req(hashlib.sha256(raw_intent).hexdigest()==sys.argv[1],"catalog-registration-intent-pin-divergent")
intent=json.loads(raw_intent)
incoming={name:get(work/name,0o600) for name in NAMES}
pins=json.loads(incoming["pins.json"])
req(pins=={"archive":intent["archiveSha256"],"manifest":intent["manifestSha256"]},
    "catalog-registration-package-pin-divergent")
_,files=seal(incoming["kit.tar"],pins)
req(get(work/"permissions_host.py",0o600)==files["permissions_host.py"] and
    get(work/"catalog_post_activation.py",0o600)==files["catalog_post_activation.py"],
    "catalog-registration-installer-divergent")
p=PathSet()
i=Install(p,incoming["kit.tar"],pins,lambda:None)
old=i.old
sys.path[:0]=[str(old/"guarded"),str(old)]
from first_origin_scope_stage import official_lock
from release_control_guard import exclusive_existing_lock
from reconciliation_entry_candidate import GUARD

with official_lock() as win, exclusive_existing_lock(GUARD/"announcer-resume.lock",owner=0) as held:
    i.stable=protected_scene(files,win,held)
    def guard_live():
        i.base_verify()
        req(i.target()==i.previous and not os.path.lexists(i.new),"catalog-registration-generation-present")
        return True
    def generation():
        current=i.p.current.resolve(strict=True)
        req(current.parent==i.p.rel,"catalog-registration-current-outside-releases")
        return current.name
    def operation():
        req(get(work/"registration-intent.json",0o600)==raw_intent,"catalog-registration-intent-drift")
        return intent["operation"]
    req(not os.path.lexists(p.unit),"catalog-registration-service-already-exists")
    unit=work/UNIT
    req(get(unit,0o600)==files[UNIT],"catalog-registration-unit-divergent")
    subprocess.run(["/usr/bin/systemd-analyze","verify",str(unit)],check=True,timeout=15,
                   stdout=subprocess.DEVNULL)
    result=register(p.state,incoming,authorization=intent,observed_operation=operation,
        current_generation=generation,guard_live=guard_live,seal_archive=seal,verify_review=_shape)
    req(not os.path.lexists(p.unit),"catalog-registration-service-already-exists")
    put(p.unit,files[UNIT],0o644)
    guard_live()
    req(get(p.unit,0o644)==files[UNIT] and get(p.state/"registration-accepted",0o600)==
        hashlib.sha256(get(p.state/"registration.json",0o600)).hexdigest().encode()+b"\n",
        "catalog-registration-readback-divergent")
    print(json.dumps({"registered":result["registered"],"activated":False,
        "guardsPreserved":len([n for n in i.baseline["oldFiles"] if n.startswith("guarded/")])==72,
        "recoveryPending":False,"handoff":"protected-service-ready"},sort_keys=True))
