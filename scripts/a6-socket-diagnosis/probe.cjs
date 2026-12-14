'use strict';
const fs=require('node:fs');
const socket='/run/odisseu-release-scope-reader/announcement-scope.sock';
const key='/run/secrets/odisseu-release-scope-reader.key';
const expected=process.argv[2];
if(process.getuid()!==1000) throw Error('UID incorreto');
const {startFromEnv}=require('/app/scripts/lib/release-scope-reader.cjs');
const env={
 ODISSEU_RELEASE_SCOPE_SOCKET:socket,
 ODISSEU_RELEASE_SCOPE_KEY_FILE:key,
 ODISSEU_RELEASE_SCOPE_SOURCE_WINDOW:'diagnostico-ro-only',
 ODISSEU_RELEASE_SCOPE_SOURCE_PLAN_HASH:'a'.repeat(64),
 ODISSEU_RELEASE_SCOPE_TARGET_SHA:'e9403a04715ca3ba6e7c67be638d805b262a6c6a',
 ODISSEU_RELEASE_SCOPE_TARGET_NODE:'sha256:73197d05af00bbe8f29cde1a8af46fa22ec09fc62de2dac481e8a55e28d2884b',
 ODISSEU_RELEASE_SCOPE_TARGET_JVM:'sha256:310d507bd1b1cfe8d5a7f086824e77ea2517ba2246bd1d42617d59624c70a583',
 ODISSEU_RELEASE_SCOPE_PREVIEW:'b'.repeat(64)
};
const timeout=setTimeout(()=>{console.error('nenhum resultado do listener');process.exit(3);},3000);
const server=startFromEnv({env,isReady:()=>true,getGroups:()=>{throw Error('not requested in this diagnostic');}});
server.on('error',err=>{
 clearTimeout(timeout);
 console.log(JSON.stringify({mode:expected,uid:process.getuid(),listen:false,code:err.code,
   syscall:err.syscall,socketExists:fs.existsSync(socket),groupsQueried:0}));
 if (!((expected==='ro'&&err.code==='EROFS'&&!fs.existsSync(socket))||
       (expected==='precreated'&&err.code==='EADDRINUSE'&&fs.existsSync(socket)))) process.exitCode=2;
});
server.on('listening',()=>{
 clearTimeout(timeout);
 const s=fs.lstatSync(socket);
 console.log(JSON.stringify({mode:expected,uid:process.getuid(),listen:true,
   socketExists:s.isSocket(),modeBits:(s.mode&0o777).toString(8),groupsQueried:0}));
 if(expected!=='rw-control'||!s.isSocket()||((s.mode&0o777)!==0o600))process.exitCode=2;
 server.close();
});
