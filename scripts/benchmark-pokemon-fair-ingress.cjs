'use strict';
// Synthetic queue/presenter only. No WhatsApp client, no Datomic connection.
// Compare identical arrival schedule and simulated delivery delay, not bot capacity.
const {performance} = require('node:perf_hooks');
const {createStagingIngress} = require('../src/js/events/dispatch/staging-ingress.cjs');
const {formatHelp} = require('../src/js/presentation/pokemon/pokemon-jvm-present.cjs');
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const percentile = (values, p) => values.length ? +(values.slice().sort((a,b)=>a-b)[Math.ceil(p*values.length)-1]).toFixed(2) : null;
const jobsFor = (rate, seconds) => Array.from({length:rate*seconds},(_,i)=>({at:i*1000/rate,chatId:`${100+i%8}@g.us`,playerId:`${1000+i%32}@c.us`}));
const burst = Array.from({length:160},(_,i)=>({at:0,chatId:`${100+i%8}@g.us`,playerId:`${1000+i%32}@c.us`}));
async function scenario(mode, schedule) {
  const ingress=createStagingIngress(), tails=new Map(), jobs=[], vals=[];
  let active=0,peakActive=0,outstanding=0,peakOutstanding=0,accepted=0,rejected=0,notices=0;
  const started=performance.now();
  function append(chat,run) {
    const previous=tails.get(chat);
    const tail=Promise.resolve(previous).catch(()=>{}).then(run);
    tails.set(chat,tail);return tail;
  }
  for(const j of schedule){
    const remain=started+j.at-performance.now();if(remain>0)await sleep(remain);
    const arrival=performance.now();
    const work=async()=>{active++;peakActive=Math.max(peakActive,active);try{
      if(!formatHelp(null,'!pk'))throw Error('empty presenter');
      await sleep(40); // Synthetic WhatsApp reply duration.
      vals.push(performance.now()-arrival);
    }finally{active--;outstanding--;}};
    if(mode==='legacy'){
      accepted++;outstanding++;peakOutstanding=Math.max(peakOutstanding,outstanding);
      jobs.push(append(j.chatId,work));
    }else{
      const previous=tails.get(j.chatId);
      const result=ingress.submit({...j,submittedAt:arrival,previous:()=>previous,run:work});
      if(result.accepted){
        accepted++;outstanding++;peakOutstanding=Math.max(peakOutstanding,outstanding);
        tails.set(j.chatId,result.completion);jobs.push(result.completion);
      }else{
        rejected++;
        jobs.push(ingress.notifyBusy(j.chatId,()=>append(j.chatId,()=>{notices++;return sleep(40);})));
      }
    }
  }
  await Promise.all(jobs);await ingress.drain();
  if(accepted!==vals.length||accepted+rejected!==schedule.length||outstanding!==0)throw Error('accounting mismatch');
  return {mode,offered:schedule.length,accepted,completed:vals.length,rejected,notices,peakActive,peakOutstanding,
    p50ms:percentile(vals,.5),p95ms:percentile(vals,.95),p99ms:percentile(vals,.99),elapsedMs:+(performance.now()-started).toFixed(2)};
}
(async()=>{const seconds=Number(process.argv[2]||5);if(!Number.isInteger(seconds)||seconds<1||seconds>60)throw Error('seconds 1..60');
  const result=[];for(const rate of [1,3,5,10])for(const mode of ['legacy','staging'])result.push({scenario:`${rate}/s`,...await scenario(mode,jobsFor(rate,seconds))});
  for(const mode of ['legacy','staging'])result.push({scenario:'burst160',...await scenario(mode,burst)});
  console.log(JSON.stringify({node:process.version,platform:process.platform,arch:process.arch,seconds,simulatedDeliveryMs:40,results:result},null,2));
})().catch(e=>{console.error(e);process.exitCode=1;});
