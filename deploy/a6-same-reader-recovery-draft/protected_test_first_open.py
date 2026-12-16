"""One-time first opening of an enrolled, never-started isolated test Node.

The signed first-open lane is distinct from restart authorization. No drain,
production path, legacy scope, retry or shell operation is reachable here.
"""
import re
import time

import environment_acceptance as a
import origin_readback_adapter as roles
import protected_test_same_node_actuation as engine

DOMAIN=b"odisseu/a6/test-first-open/v1\n"
KIND="TEST_NATIVE_FIRST_OPEN_V1"
HEX=re.compile(r"[0-9a-f]{64}\Z")
BOOT=re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
FIELDS=frozenset({"kind","environment","environmentId","generation","originJournalSha256","objectId",
                  "definitionSha256","imageDigest","attempt","openerSession","boot","nonce","issuedAt","expiresAt"})
ZERO="0001-01-01T00:00:00Z"


def signed(raw):
    m=a.obj(raw)
    a.need(set(m)==FIELDS and a.enc(m)==raw and
           m["kind"]==KIND and m["environment"]=="test" and
           all(isinstance(m[x],str) and HEX.fullmatch(m[x]) for x in
               FIELDS-{"kind","environment","boot","issuedAt","expiresAt"}) and
           isinstance(m["boot"],str) and BOOT.fullmatch(m["boot"]) and
           type(m["issuedAt"]) is int and type(m["expiresAt"]) is int and
           0<m["expiresAt"]-m["issuedAt"]<=120,"test-first-open-registration-invalid")
    return m


def identity(m):
    return {k:v for k,v in m.items() if k not in {"nonce","kind","issuedAt","expiresAt"}}


def never_started(row, binding):
    s=row["State"]; c=row["Config"]; h=row["HostConfig"]
    a.need(row["Id"]==binding["objectId"] and row["Image"]=="sha256:"+binding["imageDigest"] and
           roles.definition_digest(row)==binding["definitionSha256"] and
           row["Name"]==roles.NODE_NAME and c["User"]=="1000:1000" and
           c["Labels"]["odisseu.environment.test"]==binding["environmentId"] and
           c["Env"].count("RELEASE_ANNOUNCER_ENABLED=false")==1 and
           sum(x.startswith("RELEASE_ANNOUNCER_ENABLED=") for x in c["Env"])==1 and
           c["Env"].count("RELEASE_ANNOUNCEMENT_GROUP_BATCH=false")==1 and
           h["Privileged"] is False and h["RestartPolicy"]["Name"]=="no" and
           h["NetworkMode"]==roles.TEST_NETWORK and not h["AutoRemove"] and
           not h.get("PortBindings") and not h.get("PublishAllPorts") and
           s["Status"]=="created" and s["Pid"]==0 and not s["Running"] and not s["Dead"] and
           s["StartedAt"]==s["FinishedAt"]==ZERO and row["RestartCount"]==0,
           "test-first-open-object-not-never-started")
    roles.require_durable_maintenance(row)
    return True


class FirstOpen:
    def __init__(self,book,authority,unit_sha,clock=time.time):
        self.b,self.host,self.unit_sha,self.clock=book,authority,unit_sha,clock

    def _scene(self,want):
        actual=self.host.observe_first_open_binding(want["objectId"])
        a.need(actual==want and self.host.observe_no_legacy_lane() is True,
               "test-first-open-host-binding-divergent")
        return actual

    def open(self,raw,signature):
        m=signed(raw)
        binding=identity(m)
        prefix="first."+m["objectId"]
        with self.b.lock():
            engine.service_observation(self.unit_sha)
            a.need(type(signature) is bytes and len(signature)==64 and
                   m["issuedAt"]<=int(self.clock())<m["expiresAt"] and
                   self.host.verify_lab_enrollment_authority(DOMAIN+raw,signature) is True,
                   "test-first-open-auth-invalid")
            # No reuse even with another nonce or a newly signed challenge.
            a.need(self.b.get(prefix+".reserved") is None and
                   self.b.get(prefix+".opened") is None and self.b.get("nonce."+m["nonce"]) is None,
                   "test-first-open-already-reserved-or-opened")
            self._scene(binding)
            first=self.host.observe_first_open_capabilities(binding)
            a.need(first=={"firstOpenLane":True,"brokerPreparedBeforeStart":True,
                           "nativeInitialHandoff":True,"protectedBrokerExit":True,
                           "protectedLocalCommand":True},
                   "test-first-open-native-authorities-unavailable")
            row=self.host.observe_exact_test_node(binding)
            never_started(row,binding)
            a.need(self.host.observe_empty_unpaired_test_profile(binding) is True,"test-first-open-session-not-empty")
            booking={"kind":KIND,"runtime":binding,"requestSha256":a.sha(raw)}
            self.b.put("nonce."+m["nonce"],{"requestSha256":a.sha(raw),"kind":KIND})
            self.b.put(prefix+".reserved",booking)
            with self.host.prebind_initial_transport(booking) as lease:
                self._scene(binding)
                never_started(self.host.observe_exact_test_node(binding),binding)
                a.need(self.host.observe_durable_initial_listener(booking,lease) is True and
                       self.host.observe_empty_unpaired_test_profile(binding) is True and
                       m["issuedAt"]<=int(self.clock())<m["expiresAt"],
                       "test-first-open-listener-not-confirmed")
                self.b.put(prefix+".start-reserved",{"requestSha256":a.sha(raw),"observeOnlyAfter":True})
                # Always one official Engine command, no injected shell callback.
                # A crash/timeout here or in handoff leaves the reservation as is.
                engine.emit_engine_request("start",binding["objectId"])
                self._scene(binding)
                a.need(self.host.observe_durable_initial_listener(booking,lease) is True,
                       "test-first-open-listener-incarnation-lost")
                self.host.initial_one_shot_handoff(booking,lease)
                observed=self.host.observe_native_first_open(booking)
                self._confirm(prefix,binding,observed)
            return "test-first-open-awaits-pairing"

    def observe(self,object_id):
        a.need(isinstance(object_id,str) and HEX.fullmatch(object_id),"test-first-open-object-invalid")
        prefix="first."+object_id
        with self.b.lock():
            engine.service_observation(self.unit_sha)
            booking=self.b.get(prefix+".reserved")
            a.need(isinstance(booking,dict) and booking["kind"]==KIND and
                   booking["runtime"]["objectId"]==object_id and self.b.get(prefix+".start-reserved") is not None,
                   "test-first-open-no-start-reservation")
            binding=self._scene(booking["runtime"])
            observed=self.host.observe_native_first_open(booking)
            self._confirm(prefix,binding,observed)
            return "test-first-open-awaits-pairing"

    def _confirm(self,prefix,binding,observed):
        a.need(isinstance(observed,dict) and set(observed)=={"binding","bootstrappedNodePid",
               "bootstrappedStartedAt","nativeFdAccepted","phase"} and observed["binding"]==binding and
               observed["phase"]=="awaiting-test-pairing" and observed["nativeFdAccepted"] is True and
               type(observed["bootstrappedNodePid"]) is int and observed["bootstrappedNodePid"]>1 and
               isinstance(observed["bootstrappedStartedAt"],str) and observed["bootstrappedStartedAt"]!=ZERO,
               "test-first-open-native-result-unconfirmed")
        value={"evidenceSha256":a.sha(a.enc(observed)),"pairingProved":False}
        old=self.b.get(prefix+".opened")
        if old is None: self.b.put(prefix+".opened",value)
        else: a.need(old==value,"test-first-open-observation-changed")
