'use strict';
const {makeControl}=require('./legacy.cjs');
const [file,op]=process.argv.slice(2);
const ctl=makeControl(file);
(async()=>{
 if(op==='setup'){ctl.initializeOpen('synthetic');console.log(JSON.stringify(await ctl.suspendAndWait()));return;}
 if(op==='resume'){ctl.resume();throw Error('accepted-unexpected');}
 if(op==='initialize-open'){ctl.initializeOpen();throw Error('accepted-unexpected');}
 if(op==='publication'){
  await ctl.withPublication(()=>{throw Error('unexpected-send');});
  throw Error('accepted-unexpected');
 }
 throw Error('unknown-fixture');
})().catch(error=>{console.log(JSON.stringify({code:error.code||error.message}));process.exitCode=1;});
