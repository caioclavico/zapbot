'use strict';
// Dedicated read-only local transport. No reference to a sender or queue.
const {createHmac, timingSafeEqual}=require('node:crypto');
const fs=require('node:fs');
const net=require('node:net');
const path=require('node:path');
const candidate='8be1b9198ac22fa5c7f578a322c5ac00e2b93cb4';
const group=/^[0-9]{5,24}(?:-[0-9]{5,24})?@g\.us$/;
const lowerHex=(s,n)=>typeof s==='string'&&s.length===n&&/^[0-9a-f]+$/.test(s);
const token=(key,...parts)=>createHmac('sha256',key).update(parts.join('\n'),'ascii').digest('hex');
const currentEpoch=()=>Math.floor(Date.now()/1000);
const same=(a,b)=>lowerHex(a,64)&&timingSafeEqual(Buffer.from(a,'hex'),Buffer.from(b,'hex'));
const keys=(o,k)=>o&&Object.getPrototypeOf(o)===Object.prototype&&Object.keys(o).length===k.length&&k.every(x=>Object.hasOwn(o,x));
const reqKeys=['op','window','origin','candidate','at','nonce','mac'];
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

function createAnnouncementScopeServer({key,window,origin,clock=currentEpoch,isReady,getGroups}){
 if(!Buffer.isBuffer(key)||key.length!==32||typeof window!=='string'||!/^[a-z0-9-]{4,80}$/.test(window)||
    !lowerHex(origin,64)||typeof isReady!=='function'||typeof getGroups!=='function')throw invalid();
 const seen=new Map();
 let pending=false;
 const server=net.createServer({allowHalfOpen:true},socket=>{
  socket.setTimeout(2500,()=>socket.destroy());
  socket.on('error',()=>socket.destroy());
  let data=Buffer.alloc(0),used=false;
  const send=value=>{if(!socket.destroyed)socket.end(JSON.stringify(value)+'\n');};
  socket.on('end',()=>{if(!used)socket.destroy();});
  socket.on('data',async part=>{
   if(used||data.length+part.length>1024)return socket.destroy();
   data=Buffer.concat([data,part]);const nl=data.indexOf(10);
   if(nl<0)return;
   used=true;
   if(nl!==data.length-1)return socket.destroy();
   try{
    if(data.some(b=>b>127))return socket.destroy();
    const text=data.toString('ascii',0,nl),r=JSON.parse(text);
    if(JSON.stringify(r)!==text||!keys(r,reqKeys)||r.op!=='scope-read-v1'||r.window!==window||
       r.origin!==origin||r.candidate!==candidate||!lowerHex(r.nonce,48)||!Number.isSafeInteger(r.at))
      return send({ok:false});
    const now=clock();
    if(!Number.isSafeInteger(now)||r.at>now||now-r.at>8||
       !same(r.mac,token(key,'odisseu-scope/request-v1',window,origin,candidate,r.at,r.nonce)))
      return send({ok:false});
    for(const [id,until] of seen)if(until<now)seen.delete(id);
    if(seen.has(r.nonce)||seen.size>=256||pending||isReady()!==true)return send({ok:false});
    seen.set(r.nonce,r.at+8);
    pending=true;
    let g;
    try{g=await getGroups();}finally{pending=false;}
    if(!Array.isArray(g)||g.length<1||g.length>300||
       !g.every(x=>typeof x==='string'&&group.test(x))||new Set(g).size!==g.length)return send({ok:false});
    const at=clock();
    if(!Number.isSafeInteger(at)||at<now||at-r.at>8||isReady()!==true)return send({ok:false});
    g=[...g].sort();
    send({ok:true,window,origin,candidate,nonce:r.nonce,at,groups:g,
     mac:token(key,'odisseu-scope/response-v1',window,origin,candidate,at,r.nonce,g.join(','))});
   }catch{return send({ok:false});}
  });
 });
 server.maxConnections=8;
 return server;
}

function startFromEnv({env,isReady,getGroups}){
 const socket=env.ODISSEU_LINK_SCOPE_SOCKET;
 if(!socket)return null; // opt-in, default disabled
 trustedLocalDirectory(path.dirname(socket));
 if(path.basename(socket)!=='announcement-scope.sock')throw invalid();
 const key=readKey(env.ODISSEU_LINK_SCOPE_KEY_FILE||'');
 const server=createAnnouncementScopeServer({key,window:env.ODISSEU_LINK_SCOPE_SOURCE_WINDOW,
  origin:env.ODISSEU_LINK_SCOPE_SOURCE_PLAN_HASH,isReady,getGroups});
 // No unlink of a potentially live or untrusted socket. Deployment
 // provisioning must give this instance a fresh private socket directory.
 server.on('error',()=>{});
 server.listen(socket,()=>{try{fs.chmodSync(socket,0o600);server.unref();}catch{server.close();}});
 return server;
}

module.exports={createAnnouncementScopeServer,startFromEnv};
