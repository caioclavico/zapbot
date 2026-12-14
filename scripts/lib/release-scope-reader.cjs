'use strict';
// Dedicated read-only local transport. No reference to a sender or queue.
const {createHmac, timingSafeEqual}=require('node:crypto');
const fs=require('node:fs');
const {spawnSync}=require('node:child_process');
const net=require('node:net');
const path=require('node:path');
const digest=x=>typeof x==='string'&&/^sha256:[0-9a-f]{64}$/.test(x);
const group=/^[0-9]{5,24}(?:-[0-9]{5,24})?@g\.us$/;
const lowerHex=(s,n)=>typeof s==='string'&&s.length===n&&/^[0-9a-f]+$/.test(s);
const token=(key,...parts)=>createHmac('sha256',key).update(parts.join('\n'),'ascii').digest('hex');
const currentEpoch=()=>Math.floor(Date.now()/1000);
const same=(a,b)=>lowerHex(a,64)&&timingSafeEqual(Buffer.from(a,'hex'),Buffer.from(b,'hex'));
const keys=(o,k)=>o&&Object.getPrototypeOf(o)===Object.prototype&&Object.keys(o).length===k.length&&k.every(x=>Object.hasOwn(o,x));
const reqKeys=['op','window','origin','candidate','nodeDigest','jvmDigest','preview','at','nonce','mac'];
const invalid=()=>new Error('scope-bridge-unavailable');
function trustedLocalDirectory(dir){
 const owner=process.getuid();
 if(!path.isAbsolute(dir)||fs.realpathSync(dir)!==dir)throw invalid();
 for(let p=dir;;p=path.dirname(p)){
  const s=fs.lstatSync(p);
  if(!s.isDirectory()||![0,owner].includes(s.uid)||((s.mode&0o022)!==0&&
     !(p!==dir&&s.uid===0&&(s.mode&0o1000)!==0)))throw invalid();
  if(p===path.dirname(p))break;
 }
 const st=fs.lstatSync(dir);
 if(st.uid!==owner||(st.mode&0o777)!==0o700)throw invalid();
}
function readKey(file){
 if(!path.isAbsolute(file)||fs.realpathSync(file)!==file)throw invalid();
 const fd=fs.openSync(file,fs.constants.O_RDONLY|fs.constants.O_NOFOLLOW|fs.constants.O_NONBLOCK);
 try{
  const st=fs.fstatSync(fd);
  if(!st.isFile()||st.nlink!==1||![0,process.getuid()].includes(st.uid)||
     (st.mode&0o777)!==0o400||st.size!==32)throw invalid();
  const bytes=fs.readFileSync(fd);
  if(bytes.length!==32)throw invalid();
  return bytes;
 }finally{fs.closeSync(fd);}
}

function createAnnouncementScopeServer({key,window,origin,candidate,nodeDigest,jvmDigest,preview,clock=currentEpoch,isReady,getGroups,onRefusal=()=>{}, requireResponderProof=false}){
 if(!Buffer.isBuffer(key)||key.length!==32||typeof window!=='string'||!/^[a-z0-9-]{4,80}$/.test(window)||
    !lowerHex(origin,64)||!lowerHex(candidate,40)||!digest(nodeDigest)||!digest(jvmDigest)||nodeDigest===jvmDigest||!lowerHex(preview,64)||typeof isReady!=='function'||typeof getGroups!=='function')throw invalid();
 const seen=new Map();
 let pending=false;
 let lastDiagnosticAt=-Infinity;
 const server=net.createServer({allowHalfOpen:true},socket=>{
  socket.setTimeout(2500,()=>socket.destroy());
  socket.on('error',()=>socket.destroy());
  let data=Buffer.alloc(0),used=false,proof=null;
  const send=value=>{if(!socket.destroyed)socket.end(JSON.stringify(value)+'\n');};
  socket.on('end',()=>{if(!used)socket.destroy();});
  socket.on('data',async part=>{
   if(used||data.length+part.length>1024)return socket.destroy();
   data=Buffer.concat([data,part]);const nl=data.indexOf(10);
   if(nl<0)return;
   used=true;
   if(nl!==data.length-1)return socket.destroy();
   let authenticated=false;
   const deny=reason=>{
    if(authenticated){
     const now=clock();
     if(Number.isSafeInteger(now)&&now-lastDiagnosticAt>=30){
      lastDiagnosticAt=now;
      try{onRefusal(reason);}catch{}
     }
    }
    return send({ok:false});
   };
   try{
    if(data.some(b=>b>127))return socket.destroy();
    const text=data.toString('ascii',0,nl),r=JSON.parse(text);
    if(JSON.stringify(r)!==text||!keys(r,reqKeys)||r.window!==window||
       r.origin!==origin||r.candidate!==candidate||r.nodeDigest!==nodeDigest||
       r.jvmDigest!==jvmDigest||r.preview!==preview||
       !lowerHex(r.nonce,48)||!Number.isSafeInteger(r.at))
      return send({ok:false});
    const now=clock();
    if(!Number.isSafeInteger(now)||r.at>now||now-r.at>8||
       !same(r.mac,token(key,r.op==='release-scope-authenticate-v2'?'odisseu-scope/authenticate-v2':'odisseu-scope/request-preflight-v1',window,origin,candidate,nodeDigest,jvmDigest,preview,r.at,r.nonce)))
      return send({ok:false});
    authenticated=true;
    if(r.op==='release-scope-authenticate-v2'&&requireResponderProof&&!proof){
     proof={at:r.at,nonce:r.nonce};
     data=Buffer.alloc(0);
     used=false;
     socket.write(JSON.stringify({op:'release-scope-responder-v2',nonce:r.nonce,at:now,
      mac:token(key,'odisseu-scope/responder-v2',window,origin,candidate,nodeDigest,jvmDigest,preview,now,r.nonce)})+'\n');
     return;
    }
    if(r.op!=='release-scope-read-v1'||(requireResponderProof&&(!proof||proof.at!==r.at||proof.nonce!==r.nonce)))
     return deny('missing-responder-proof');
    for(const [id,until] of seen)if(until<now)seen.delete(id);
    if(seen.has(r.nonce))return deny('replay');
    if(seen.size>=256||pending)return deny('busy');
    if(isReady()!==true)return deny('not-ready');
    seen.set(r.nonce,r.at+8);
    pending=true;
    let g;
    try{g=await getGroups();}catch{return deny('provider-error');}finally{pending=false;}
    if(!Array.isArray(g)||g.length<1||g.length>300||
       !g.every(x=>typeof x==='string'&&group.test(x))||new Set(g).size!==g.length)return deny('provider-result-invalid');
    const at=clock();
    if(!Number.isSafeInteger(at)||at<now||at-r.at>8)return deny('read-deadline');
    if(isReady()!==true)return deny('readiness-changed');
    g=[...g].sort();
    send({ok:true,window,origin,candidate,nonce:r.nonce,at,groups:g,
     mac:token(key,'odisseu-scope/response-preflight-v1',window,origin,candidate,nodeDigest,jvmDigest,preview,at,r.nonce,g.join(','))});
   }catch{return deny('uncategorized');}
  });
 });
 server.maxConnections=8;
 return server;
}

function startFromEnv({env,isReady,getGroups}){
 const socket=env.ODISSEU_RELEASE_SCOPE_SOCKET;
 if(!socket)return null; // opt-in, default disabled
 trustedLocalDirectory(path.dirname(socket));
 if(path.basename(socket)!=='announcement-scope.sock')throw invalid();
 // Only the fixed inherited descriptor is supported. The host launcher must
 // validate its provenance before exec. Check the bound address and read-only
 // mount from this runtime before starting the request handler.
 if(env.ODISSEU_RELEASE_SCOPE_FD!=='3'||!fs.fstatSync(3).isSocket())throw invalid();
 const check=spawnSync(path.join(__dirname,'verify-scope-fd'),[socket],
  {stdio:['ignore','ignore','ignore',3],timeout:1000,env:{}});
 if(check.error||check.status!==0)throw new Error('scope-fd-guard:'+String(check.status)+':'+String(check.error?.code||''));
 const key=readKey(env.ODISSEU_RELEASE_SCOPE_KEY_FILE||'');
 const server=createAnnouncementScopeServer({key,window:env.ODISSEU_RELEASE_SCOPE_SOURCE_WINDOW,
  origin:env.ODISSEU_RELEASE_SCOPE_SOURCE_PLAN_HASH,candidate:env.ODISSEU_RELEASE_SCOPE_TARGET_SHA,
  nodeDigest:env.ODISSEU_RELEASE_SCOPE_TARGET_NODE,jvmDigest:env.ODISSEU_RELEASE_SCOPE_TARGET_JVM,
  preview:env.ODISSEU_RELEASE_SCOPE_PREVIEW,isReady,getGroups,requireResponderProof:true,
  onRefusal:reason=>console.warn('[announcement-scope] authenticated read refused:',reason)});
 // No unlink of a potentially live or untrusted socket. Deployment
 // provisioning must give this instance a fresh private socket directory.
 server.on('error',()=>{});
 // Wrapping the listening FD in net.Server.listen calls listen(2) again
 // in libuv, replacing the opener credentials recorded by the kernel.
 // Accept without touching listen(2); only wrap each connected FD in Node.
 const inherited=require('./scope-accept-fd.node');
 inherited.prepare();
 const live=new Set();
 let closed=false;
 const timer=setInterval(()=>{
  try{
   for(let i=live.size;i<server.maxConnections;i++){
    const fd=inherited.acceptOne();
    if(fd<0)break;
    let client;
    try{client=new net.Socket({fd,readable:true,writable:true,allowHalfOpen:true});}
    catch(e){fs.closeSync(fd);throw e;}
    live.add(client);
    client.once('close',()=>live.delete(client));
    server.emit('connection',client);
   }
  }catch(e){server.close();server.emit('error',e);}
 },25).unref();
 server.close=(callback)=>{
  if(closed)return server;
  closed=true;
  clearInterval(timer);
  fs.closeSync(3);
  for(const client of live)client.destroy();
  if(typeof callback==='function')server.once('close',callback);
  process.nextTick(()=>server.emit('close'));
  return server;
 };
 return server;
}

async function eligibleGroups({activeGroups, authorized, permits}) {
 const rows=await activeGroups();
 if(!Array.isArray(rows)||rows.length>10000||!rows.every(id=>typeof id==='string'&&group.test(id)))
  throw invalid();
 return [...new Set(rows)].filter(id=>authorized(id)===true&&permits(id)===true).sort();
}

module.exports={createAnnouncementScopeServer,startFromEnv,eligibleGroups};
