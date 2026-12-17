"""Derive native test-only identity response from exact reviewed source anchors."""
from pathlib import Path
import sys


def once(s,old,new):
    if s.count(old)!=1:
        raise ValueError("test-linked-device-source-anchor-divergent")
    return s.replace(old,new)


def core(s):
    s=once(s,'          diagnostico (saude/criar)\n          ;; STAGING_ALLOW_QR',
'''          lab-linked-device (.bind (js/require "../scripts/lib/test-native-linked-device.cjs")
                                   client (.-env js/process))
          diagnostico (saude/criar)
          ;; STAGING_ALLOW_QR''')
    return once(s,'''                #js {:env (.-env js/process)
                     :isReady''','''                #js {:env (.-env js/process)
                     :getTestWaIdentity lab-linked-device
                     :isReady''')


def reader(s):
    s=once(s,"clock=currentEpoch,isReady,getGroups,onRefusal=", "clock=currentEpoch,isReady,getGroups,getTestWaIdentity,onRefusal=")
    s=once(s,"    let g;\n    try{g=await getGroups();}catch{return deny('provider-error');}finally{pending=false;}",
'''    let g, identity;
    try{
      if(typeof getTestWaIdentity!=='function')return deny('missing-linked-device-provider');
      g=await getGroups();
      identity=await getTestWaIdentity(key,origin);
    }catch{return deny('provider-error');}finally{pending=false;}
    if(!identity||Object.keys(identity).sort().join(',')!=='deviceTag,pairingRequired,subjectTag'||
       !lowerHex(identity.deviceTag,64)||!lowerHex(identity.subjectTag,64)||
       identity.subjectTag===identity.deviceTag||typeof identity.pairingRequired!=='boolean')
      return deny('linked-device-provider-invalid');''')
    s=once(s,"at,groups:g,\n     mac:token(key,'odisseu-scope/response-preflight-v1',window,origin,candidate,nodeDigest,jvmDigest,preview,at,r.nonce,g.join(','))",
'''at,groups:g,...identity,
     mac:token(key,'odisseu/test-wa-linked-response/v1',window,origin,candidate,nodeDigest,jvmDigest,preview,
       at,r.nonce,g.join(','),identity.subjectTag,identity.deviceTag,identity.pairingRequired?'1':'0')''')
    s=once(s,"function startFromEnv({env,isReady,getGroups})",
         "function startFromEnv({env,isReady,getGroups,getTestWaIdentity})")
    return once(s,"isReady,getGroups,requireResponderProof:true,",
         "isReady,getGroups,getTestWaIdentity,requireResponderProof:true,")


if __name__=="__main__":
    pc,pr,oc,orr=map(Path,sys.argv[1:])
    result=core(pc.read_text()),reader(pr.read_text())
    for dest,new in zip((oc,orr),result):
        with dest.open("x") as f:
            f.write(new)
