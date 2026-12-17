"""Read-only reconciliation of an exited lab attempt; no restart authority."""
import base64,json,os,re,subprocess,sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
sys.path.insert(0,"/usr/local/lib/odisseu-a6-test-origin-supervisor")
import environment_acceptance as a
import same_node_dispatcher as d
import origin_readback_adapter as r
import protected_test_first_open as first
import protected_test_supervisor as supervisor
DOMAIN=b"odisseu/a6/test-bootstrap-exited-43-observation/v1\n"

def review():
    a.need(os.geteuid()==os.getegid()==0 and Path("/proc/1/comm").read_text().strip()=="systemd",
           "test-exit-observation-not-lab-root")
    m,ident=supervisor.signed_manifest()
    g=a.ROOT/"genesis"
    journal=a.obj(a.private(g/"attempt.json"))
    ro_raw=a.private(a.ROOT/"node-role.json");role=a.obj(ro_raw)
    pub=a.private(a.AUTH/"issuer.pub")
    a.verify_signature(ro_raw,a.private(a.ROOT/"node-role.sig",128),pub)
    row=r.inspect_lab_node(role["objectId"]);st=row["State"]
    a.need(role["environmentId"]==ident==journal["environmentId"] and role["objectId"]==journal["objectId"] and
        (row["Image"],row["Id"])==("sha256:"+role["imageDigest"],role["objectId"]) and
        st["Status"]=="exited" and st["Pid"]==0 and st["ExitCode"]==43 and
        not st["Running"] and st["StartedAt"]!="0001-01-01T00:00:00Z" and
        not subprocess.check_output(["/usr/bin/docker","ps","-q"],timeout=8).strip(),
        "test-exit-observation-node-or-lab-not-stopped")
    actual=r.definition(row); network=r.TEST_NETWORK
    a.need(set(actual["Networks"])=={network} and actual["Networks"][network]["Aliases"]==[row["Id"][:12]]
        and a.HEX.fullmatch(actual["Networks"][network]["NetworkID"]) and
        actual["HostConfig"]["OomKillDisable"] is None,"test-exit-observation-new-definition-shape")
    enroll=actual|{"HostConfig":actual["HostConfig"]|{"OomKillDisable":False},
          "Networks":{network:actual["Networks"][network]|{"NetworkID":"","Aliases":None}}}
    a.need(a.sha(a.enc(enroll))==role["definitionSha256"]==journal["definitionSha256"],
           "test-exit-observation-signed-definition-not-reconstructed")
    name="first."+role["objectId"]
    book=d.Book(g/"same-node-dispatch")
    with book.lock():
        reserved=book.get(name+".reserved")
        rt=reserved["runtime"]
        start=book.get(name+".start-reserved")
        listening=book.get(name+".broker-listening")
        a.need(reserved["kind"]==first.KIND and rt["environmentId"]==ident and rt["objectId"]==role["objectId"] and
                rt["generation"]==(g/"current").resolve(strict=True).name and
                rt["definitionSha256"]==role["definitionSha256"] and
                start=={"requestSha256":reserved["requestSha256"],"observeOnlyAfter":True} and
                listening["reserveSha256"]==a.sha(a.enc(reserved)) and
                all(book.get(name+"."+x) is None for x in ("broker-claim","native-send","opened","isolated-retire-confirmed")),
                "test-exit-observation-journal-divergent")
    return {"kind":"TEST_BOOTSTRAP_43_TERMINAL_OBSERVATION_V1","environment":"test",
            "environmentId":ident,"generation":rt["generation"],"attempt":rt["attempt"],
            "objectId":role["objectId"],"signedPriorDefinition":role["definitionSha256"],
            "observedDefinition":a.sha(a.enc(actual)),"startReserved":True,"actuallyStarted":True,
            "exitCode":43,"pid":0,"startedAt":st["StartedAt"],"finishedAt":st["FinishedAt"],
            "nativeClaimSent":False,"descriptorSent":False,"noReplay":True,
            "normalizedFields":["HostConfig.OomKillDisable","NetworkSettings.Networks.Aliases","NetworkSettings.Networks.NetworkID"],
            "bootstrapSubcheck":"not-observed","ready":False,"restartAuthorized":False,
            "observerSha256":a.sha(a.private(Path(__file__)))}


if __name__=="__main__":
    obs=review(); raw=a.enc(obs)
    if sys.argv[1:]==["prepare"]:
        print(base64.b64encode(raw).decode())
    elif sys.argv[1:]==["retain-only"]:
        sealed=a.private(HERE/"observation.json")
        assert sealed==raw
        sig=a.private(HERE/"observation.sig",128)
        a.verify_signature(DOMAIN+sealed,sig,a.private(a.AUTH/"issuer.pub"))
        dest=a.ROOT/"genesis"/"failed-bootstrap-observations"
        dest.mkdir(mode=0o700,exist_ok=True);a.private_dir(dest)
        name=obs["attempt"]
        a.need(a.HEX.fullmatch(name),"test-exit-observation-attempt-invalid")
        a.write_new(dest/(name+".json"),sealed)
        a.write_new(dest/(name+".sig"),sig)
        print("test-bootstrap-exit-43-observation-retained; replay-forbidden; readiness:false")
    else:
        raise SystemExit("test-exit-observation-arguments-refused")
