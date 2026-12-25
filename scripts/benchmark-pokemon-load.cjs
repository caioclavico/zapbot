'use strict';
// Benchmark isolado: somente loopback, base recém-criada, sem sessão WhatsApp.
const assert = require('node:assert/strict');
const {spawn,execFileSync} = require('node:child_process');
const {performance,monitorEventLoopDelay} = require('node:perf_hooks');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const net = require('node:net');
const {randomUUID} = require('node:crypto');
const {createClient,trustedIdentityFromMessage,stableOperationId} = require('../src/js/adapters/http/pokemon-jvm-client.cjs');
const present = require('../src/js/presentation/pokemon/pokemon-jvm-present.cjs');
const root = path.resolve(__dirname,'..');
const sleep = ms => new Promise(r=>setTimeout(r,ms));
const round = x => Math.round(x*100)/100;
const summary = xs => {
  const s = [...xs].sort((a,b)=>a-b);
  const p = n => s.length ? round(s[Math.ceil(n*s.length)-1]) : null;
  return {n:s.length,p50:p(.5),p95:p(.95),p99:p(.99),max:p(1)};
};
const settings = {
  users: Number(process.env.BENCH_USERS || 80),
  groups: Number(process.env.BENCH_GROUPS || 20),
  seconds: Number(process.env.BENCH_SECONDS || 30),
  maxPending: 80,
  rates: [1,3,5,10,20],
  heap: 2048
};
for (const key of ['users','groups','seconds']) assert(Number.isInteger(settings[key]) && settings[key]>0 && settings[key]<= (key==='seconds'?120:200), key);
assert(settings.groups<=settings.users);
async function port() {
  const s=net.createServer();
  await new Promise((resolve,reject)=>s.once('error',reject).listen(0,'127.0.0.1',resolve));
  const p=s.address().port;
  await new Promise(r=>s.close(r)); return p;
}
const uid = randomUUID();
const fixture = fs.mkdtempSync(path.join(os.tmpdir(),'odisseu-load-'));
let networkAttempts=0;
global.fetch=async()=>{networkAttempts++;throw Error('Rede externa proibida no benchmark');};
process.env.ODISSEU_SPRITE_CACHE_DIR=path.join(fixture,'sprites');
delete process.env.ODISSEU_LOCAL_POKEMON_ART_DIR;
// Renderizadores registram diagnósticos; stdout fica reservado ao JSON.
console.log=(...args)=>console.error(...args);
const media = require('../src/js/presentation/pokemon/pokemon-jvm-media.cjs');
const catalog = require('../src/js/catalog/pokemon/pokemon-pokeapi.cjs');
const cpuSample = pid => {
  try {const [rss,cpu]=execFileSync('ps',['-o','rss=,pcpu=','-p',String(pid)],{encoding:'utf8'}).trim().split(/\s+/).map(Number);return {rssMb:round(rss/1024),cpuPct:cpu};}
  catch {return null;}
};
const ids = Array.from({length:settings.users},(_,i)=>({chatId:'bench-'+uid+'-g'+(i%settings.groups)+'@g.us',playerId:'bench-'+uid+'-p'+i+'@c.us'}));
function identity(user,requestId,command) {
  return trustedIdentityFromMessage({fromMe:false,from:user.chatId,author:user.playerId,id:{_serialized:requestId},body:'!pk '+command});
}
async function main(){
  const p=await port(), token=randomUUID(), db=path.join(fixture,'db');
  const env=Object.fromEntries(['PATH','HOME','JAVA_HOME','CLJ_CONFIG','GITLIBS','LANG','LC_ALL','HTTPS_PROXY','HTTP_PROXY','NO_PROXY'].filter(k=>process.env[k]).map(k=>[k,process.env[k]]));
  Object.assign(env,{ODISSEU_BRIDGE_HOST:'127.0.0.1',ODISSEU_BRIDGE_PORT:String(p),ODISSEU_BRIDGE_TOKEN:token,ODISSEU_BRIDGE_MAINTENANCE_TOKEN:randomUUID(),ODISSEU_BRIDGE_SYSTEM:'bench-'+uid,ODISSEU_BRIDGE_STORAGE:db,ODISSEU_BRIDGE_DB:'pokemon-benchmark',ODISSEU_BRIDGE_SEED:'false',ODISSEU_BRIDGE_RAID_AUTO_TICK:'false'});
  const log=fs.openSync(path.join(fixture,'bridge.log'),'w');
  const jvm=spawn(process.env.CLOJURE_BIN||'clojure',['-J-Xms256m','-J-Xmx2048m','-J-XX:ActiveProcessorCount=4','-J-XX:+UseG1GC','-M','-m','odisseu.bridge.http-server'],{cwd:root,env,stdio:['ignore',log,log]});
  fs.closeSync(log);
  let spawnError;
  jvm.on('error',err=>{spawnError=err;});
  const client=createClient({baseUrl:'http://127.0.0.1:'+p,token,connectTimeoutMs:2000,timeoutMs:8000});
  let seq=0, stage='boot';
  try {
    let healthy=false;
    for(let i=0;i<180;i++){
      if(spawnError)throw spawnError;
      if(jvm.exitCode!==null)throw Error('JVM exited '+jvm.exitCode);
      try{if((await client.health()).status==='up'){healthy=true;break;}}catch{}
      await sleep(1000);
    }
    assert(healthy,'bridge unhealthy');
    stage='seed';
    for(const user of ids){
      const id=identity(user,'setup-'+(++seq),'iniciar');
      await client.ensureTrainer(id);
      const save=await client.listSaves(id);
      const active={...id,saveId:save.activeSaveId,fenceGeneration:save.fenceGeneration};
      await client.startJourney({...active,operationId:stableOperationId(id.requestId,'start')});
      await client.chooseStarter({...active,choice:'bulbasaur',operationId:stableOperationId(id.requestId,'starter')});
      await client.claimBagKit({...id,operationId:stableOperationId(id.requestId,'kit')});
      const bag=await client.getInventory(id);
      assert(bag,'inventário fixture');
    }
    const raidFixtures={opened:0,rejected:{}};
    for(const user of ids.slice(0,Math.ceil(settings.groups/4))){
      const a=identity(user,'raid-fixture-'+(++seq),'raid abrir pedra');
      const save=await client.getActiveSave(a);
      try{
        await client.openRaid({...a,saveId:save.activeSaveId,fenceGeneration:save.fenceGeneration,ginasio:'pedra',operationId:stableOperationId(a.requestId,'raid-open')});
        raidFixtures.opened++;
      }catch(err){raidFixtures.rejected[err.code||err.name]=(raidFixtures.rejected[err.code||err.name]||0)+1;}
    }
    const hot=async(user,kind,stat)=>{
      const id=identity(user,'bench-'+(++seq),kind);
      const request = async fn=>{const t=performance.now();try{return await fn();}finally{stat.http.push(performance.now()-t);}};
      const mut=async(suffix)=>{const a=await request(()=>client.getActiveSave(id));return {...id,saveId:a.activeSaveId,fenceGeneration:a.fenceGeneration,operationId:stableOperationId(id.requestId,suffix)};};
      let text,image;
      async function render(fn){const t=performance.now();try{return await fn();}finally{stat.images.push(performance.now()-t);}}
      if(kind==='treinador'){const data=await request(()=>client.getTrainer(id));text=present.formatTrainer(data,'Treinador sintético');image=await render(()=>media.renderTrainerCard(data.ativo,{playerName:'Treinador sintético',character:data.trainerCharacter,profile:data.profile,title:data.titulo||data.titleLabel}));}
      else if(kind==='mochila'){const data=await request(()=>client.getInventory(id));const missions=await request(()=>client.getMissions(id));data.pendingRewards=missions.pendingRewards;text=present.formatInventory(data);}
      else if(kind==='missoes'){text=present.formatMissions(await request(()=>client.getMissions(id)));}
      else if(kind==='raid'){const raid=await request(()=>client.getActiveRaid(id));text=raid?.raid?present.formatRaidStatus(raid):present.formatRaidEmpty();if(raid?.raid)stat.activeRaidReads++;}
      else {
        const enc=await request(()=>client.getEncounter(id));
        const encounter=enc?.encounter;
        if(encounter?.battleId && encounter.aguardandoCaptura){
          const body=await mut('capture');
          const data=await request(()=>client.attemptEncounterCapture({...body,battleId:encounter.battleId,bola:'1'}));
          text=present.formatCaptureResult(data);
          image=await render(()=>media.renderCaptureBall({bola:'pokebola',capturou:data.capturou,fugiu:data.fugiu,pokemon:data.pokemon}));stat.captures++;
        } else if(encounter?.battleId && encounter.active && Number.isInteger(encounter.turnIndex)){
          const body=await mut('turn');
          const data=await request(()=>client.confirmBattleTurn({...body,battleId:encounter.battleId,expectedTurnIndex:encounter.turnIndex,action:'attack',moveIndex:0}));
          text=present.formatBattleTurn(data);const b=data.battle||{}; image=await render(()=>media.renderHuntArena({area:b.area||encounter.area,pokemonX:b.pokemonX||encounter.pokemonX,pokemonO:b.pokemonO||encounter.pokemonO,aguardandoCaptura:!!b.aguardandoCaptura,caption:text,mostrarEntrada:false}));stat.turns++;
        } else {
          const plan=await request(()=>client.getHuntPlan(id));
          text=present.formatHuntEligibility(plan);
          if(!text){
            const candidates=await catalog.buildHuntCandidates(plan);
            const body=await mut('hunt');
            const result=await request(()=>client.startHunt({...body,areaId:plan.area.id,climaId:plan.clima.id,tiposEncontro:plan.tiposEncontro,surto:plan.surto,poderAlvo:plan.poderAlvo,candidates}));
            text=present.formatHuntStart(plan,result);const b=result.battle||{};image=await render(()=>media.renderHuntArena({area:result.area||plan.area,pokemonX:b.pokemonX,pokemonO:result.selvagem||b.pokemonO,caption:text,mostrarEntrada:true}));
            stat.hunts++;
          }else stat.businessBlocks++;
        }
      }
      const envelope=present.envelope(id.requestId,text,{image});assert(envelope.messages.length>0,'resposta vazia');
      stat.messages+=envelope.messages.length;
      if(image?.base64) stat.bytes+=Buffer.from(image.base64,'base64').length;
      // Transporte simulado: somente valida o envelope; nenhuma sessão ou envio.
    };
    const results=[];
    const mix=['treinador','mochila','cacar','missoes','cacar','raid','cacar','mochila','treinador','cacar'];
    const wavesOnly=process.argv.includes('--waves-only');
    const stages=[{rate:1,warm:true,seconds:10},...(wavesOnly?
      [Math.min(30,settings.users),Math.min(80,settings.users)].map(wave=>({wave,rate:null,seconds:null})):
      settings.rates.map(rate=>({rate,seconds:rate===20?10:settings.seconds})))];
    for(const {rate,warm=false,seconds,wave=null} of stages){
      stage=wave?'wave '+wave:'rate '+rate;
      const total=wave||seconds*rate, start=performance.now();
      const stat={http:[],images:[],captures:0,turns:0,hunts:0,activeRaidReads:0,businessBlocks:0,messages:0,bytes:0};
      const loop=monitorEventLoopDelay({resolution:10});loop.enable();
      const pending=new Set(), busy=new Set(), latency=[], queueDelay=[], errors={}, resources=[], byCommand={};
      let peak=0,dropped=0,complete=0;
      const timer=setInterval(()=>resources.push({jvm:cpuSample(jvm.pid),node:cpuSample(process.pid)}),1000);
      try{
        for(let i=0;i<total;i++){
          const due=wave?start:start+i*1000/rate;if(!wave)await sleep(Math.max(0,due-performance.now()));
          const actual=performance.now();const user=ids[(i+results.length*17)%ids.length];
          if(pending.size>=settings.maxPending||busy.has(user.playerId)){dropped++;continue;}
          busy.add(user.playerId);
          const command=mix[i%mix.length]; const c=byCommand[command] ||= {ok:0,errors:0,times:[]};
          const op=hot(user,command,stat).then(()=>{complete++;c.ok++;}).catch(err=>{c.errors++;return Promise.reject(err);}).catch(err=>{const key=err.code||err.name||'unknown';errors[key]=(errors[key]||0)+1; if(Object.values(errors).reduce((a,b)=>a+b,0)<=3) console.error(stage,key,err.message);}).finally(()=>{latency.push(performance.now()-due);c.times.push(performance.now()-due);queueDelay.push(actual-due);busy.delete(user.playerId);pending.delete(op);});
          pending.add(op);peak=Math.max(peak,pending.size);
        }
        await Promise.all(pending);
      } finally{clearInterval(timer);loop.disable();}
      const duration=(performance.now()-start)/1000;
      results.push({warm,rate,seconds,wave,offered:total,accepted:total-dropped,complete,dropped,errors,elapsedSeconds:round(duration),completedPerSecond:round(complete/duration),peakInFlight:peak,latencyMs:summary(latency),schedulerDelayMs:summary(queueDelay),httpMs:summary(stat.http),imageMs:summary(stat.images),nodeEventLoopP99Ms:round(loop.percentile(99)/1e6),resources,byCommand:Object.fromEntries(Object.entries(byCommand).map(([k,v])=>[k,{ok:v.ok,errors:v.errors,ms:summary(v.times)}])),counts:{...stat,http:undefined,images:undefined}});
      console.error('stage finished',stage,complete,total,errors);
    }
    process.stdout.write(JSON.stringify({scope:'Datomic Local + bridge HTTP + Node presenter + transporte simulado',commit:execFileSync('git',['rev-parse','HEAD'],{cwd:root,encoding:'utf8'}).trim(),host:{platform:os.platform(),arch:os.arch(),cpus:os.cpus().length,ram:os.totalmem(),node:process.version},settings,raidFixtures,networkAttempts,results},null,2)+'\n');
  }catch(e){console.error('Failed',stage,e.message,fs.readFileSync(path.join(fixture,'bridge.log'),'utf8').slice(-5000));throw e;}
  finally{client.close();if(jvm.exitCode===null){jvm.kill('SIGTERM');await Promise.race([new Promise(r=>jvm.once('exit',r)),sleep(5000)]);if(jvm.exitCode===null)jvm.kill('SIGKILL');}fs.rmSync(fixture,{recursive:true,force:true});}
}

async function imagesOnly(){
  const x={species:'bulbasaur',nome:'Bulbasaur',tipos:['grass'],hp:20,'hp-atual':19,nivel:5};
  const o={species:'charmander',nome:'Charmander',tipos:['fire'],hp:20,'hp-atual':18,nivel:5};
  const results={};
  try{
    for(const [name,fn] of Object.entries({
      hunt:()=>media.renderHuntArena({area:'floresta',pokemonX:x,pokemonO:o}),
      trainer:()=>media.renderTrainerCard(x,{playerName:'Treinador sintético'}),
      raid:()=>media.renderRaidBattleCard({chefe:o,atacante:x,renderPhase:'raid-attack'})
    })){
      const times=[];let bytes=0;
      for(let i=0;i<23;i++){
        const t=performance.now(), card=await fn();
        assert(card?.base64,'empty '+name);bytes=Buffer.from(card.base64,'base64').length;
        if(i>=3)times.push(performance.now()-t);
      }
      results[name]={...summary(times),bytes};
    }
    process.stdout.write(JSON.stringify({scope:'images-only offline silhouettes, no game/DB/WhatsApp',networkAttempts,results},null,2)+'\n');
  }finally{fs.rmSync(fixture,{recursive:true,force:true});}
}
(process.argv.includes('--images-only')?imagesOnly():main()).catch(e=>{console.error(e);process.exitCode=1;});
