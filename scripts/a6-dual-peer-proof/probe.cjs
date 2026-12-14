'use strict';
const {startFromEnv}=require('/app/scripts/lib/release-scope-reader.cjs');
try {
 const s=startFromEnv({env:process.env,isReady:()=>true,getGroups:()=>{process.stdout.write('GROUP-CALL\n');return ['12345@g.us'];}});
 if(!s)process.exit(3);
 s.on('error',()=>process.exit(4));
 setTimeout(()=>{s.close();process.exit(0);},12000).unref();
 setInterval(()=>{},1000);
} catch (e) { console.error(e.stack); process.exit(4); }
