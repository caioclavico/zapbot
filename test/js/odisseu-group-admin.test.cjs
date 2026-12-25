'use strict';
const t = require('node:test');
const a = require('node:assert/strict');
const {inspectGroupAdmin} = require('../../src/js/adapters/whatsapp/odisseu-group-admin.cjs');

const gid = '12345-98765@g.us';
const phone = '51001@c.us';
const lid = '72037@lid';
const self = '51002@c.us';
const selfLid = '90049@lid';
const member = (id, admin = false, owner = false) => ({id:{_serialized:id},isAdmin:admin,isSuperAdmin:owner});
function mock(participants, options = {}) {
  const chat = {id:{_serialized:options.group || gid},participants};
  const message = {
    from:gid,author:options.actor || phone,
    client:{info:{wid:{_serialized:self}},getContactLidAndPhone:options.resolve},
    getChat:options.chat || (async () => chat),
  };
  return message;
}

t('um admin e o dono do grupo são reconhecidos por ID atual, sem consulta de aliases', async () => {
  for (const flags of [[true,false],[false,true]]) {
    const m = mock([member(phone,...flags)],{resolve:()=>a.fail('exact membership is sufficient')});
    a.equal((await inspectGroupAdmin(m)).actor,'admin');
  }
});

t('cruza o par oficial nos dois sentidos, inclusive para conferir o cargo do bot', async () => {
  const resolve = async ids => ids[0] === self ? [{lid:selfLid,pn:self}] : [{lid,pn:phone}];
  const first = await inspectGroupAdmin(mock([member(lid,true),member(selfLid,true)], {resolve}),{checkBot:true});
  a.equal(first.actor,'admin');
  a.equal(first.bot,'admin');
  const second = await inspectGroupAdmin(mock([member(phone,true)],{resolve,actor:lid}));
  a.equal(second.actor,'admin');
});

t('o cargo atual prevalece, inclusive para pessoa que perdeu o cargo', async () => {
  const m = mock([member(phone,false)],{resolve:()=>a.fail('denial must not consult alternatives')});
  a.equal((await inspectGroupAdmin(m)).actor,'not-admin');
  const viaAlias = mock([member(lid,false)],{resolve:async()=>[{lid,pn:phone}]});
  a.equal((await inspectGroupAdmin(viaAlias)).actor,'not-admin');
});

t('falha de verificação não concede acesso nem afirma que a pessoa deixou de ser admin', async () => {
  const other = '51003@c.us';
  const cases = [
    mock([member(other,true)],{resolve:async()=>{throw Error('whatsapp unavailable');}}),
    mock([{id:{_serialized:phone}}]),
    mock([member(lid,true)],{resolve:async()=>[{lid,pn:other}]}),
    mock([member(phone,true),member(phone,false)]),
  ];
  for (const message of cases) a.equal((await inspectGroupAdmin(message)).actor,'unavailable');
});

t('a lista deve pertencer ao grupo e estar disponível; tenta novamente em falhas transitórias', async () => {
  let reads = 0;
  const retry = mock([], {chat:async()=> {
    if (++reads < 2) throw Error('temporarily offline');
    return {id:{_serialized:gid},participants:[member(phone,true)]};
  }});
  a.equal((await inspectGroupAdmin(retry)).actor,'admin');
  a.equal(reads,2);
  a.equal((await inspectGroupAdmin(mock([member(phone,true)],{group:'34567@g.us'}))).actor,'unavailable');
  a.equal((await inspectGroupAdmin(mock([]))).actor,'unavailable');
});

t('o bot precisa do cargo para remoção e a lista explícita de operadores é preservada', async () => {
  const noBotRole = await inspectGroupAdmin(mock([member(phone,true),member(self,false)]),{checkBot:true});
  a.equal(noBotRole.actor,'admin');
  a.equal(noBotRole.bot,'not-admin');
  const dm = {from:phone};
  a.equal((await inspectGroupAdmin(dm)).actor,'not-admin');
  a.equal((await inspectGroupAdmin(dm,{configured:[phone]})).actor,'admin');
  a.equal((await inspectGroupAdmin(dm,{configured:[phone],requireGroup:true})).actor,'not-admin');
  const configured = await inspectGroupAdmin(mock([member(self,false)]),{configured:[phone],checkBot:true});
  a.equal(configured.actor,'admin');
  a.equal(configured.bot,'not-admin');
});

t('normaliza Wid estruturado no autor, grupo e participante sem recorrer ao .env', async () => {
  const m=mock([{id:{user:'51001',server:'c.us'},isAdmin:true,isSuperAdmin:false}],
    {actor:{user:'51001',server:'c.us'}});
  m.from={user:'12345-98765',server:'g.us'};
  a.equal((await inspectGroupAdmin(m)).actor,'admin');
});

t('atualiza só o grupo do comando quando a lista comum não reconhece o admin', async () => {
  const m=mock([member('51003@c.us',true)]);
  let refreshes=0;
  m.client.pupPage={evaluate:async (_reader,group)=>{
    a.equal(group,gid);
    refreshes++;
    return {id:group,participants:[member(phone,true)]};
  }};
  a.equal((await inspectGroupAdmin(m)).actor,'admin');
  a.equal(refreshes,1);
  m.client.pupPage.evaluate=async (_reader,group)=>({id:group,participants:[member(phone,false)]});
  a.equal((await inspectGroupAdmin(m)).actor,'not-admin');
});

t('não reabre cargo negado ou contraditório via uma leitura alternativa', async () => {
  const cases=[
    [member(phone,false)],
    [member(phone,true),member(phone,false)],
  ];
  for (const participants of cases) {
    const m=mock(participants);
    m.client.pupPage={evaluate:()=>a.fail('do not override denial or inconsistent roles')};
    a.equal((await inspectGroupAdmin(m)).actor, participants.length===1?'not-admin':'unavailable');
  }
});

t('metadados de outro grupo ou indisponíveis não concedem permissão', async () => {
  const m=mock([member('51003@c.us',true)]);
  m.client.pupPage={evaluate:async()=>({id:'55555-66666@g.us',participants:[member(phone,true)]})};
  a.equal((await inspectGroupAdmin(m)).actor,'unavailable');
});

t('o adaptador consulta o cargo no metadado atualizado, mesmo quando a primeira leitura não o tem', async () => {
  const m=mock([member('51003@c.us',true)]);
  const previous=global.window;
  let refreshed=false;
  const snapshot=()=>({
    id:{_serialized:gid},
    ...(refreshed ? {
      groupMetadata:{participants:{serialize:()=>
        [{id:{user:'51001',server:'c.us'},isAdmin:true,isSuperAdmin:false}]}}
    } : {}),
  });
  global.window={
    WWebJS:{getChat:async(id,options)=>{
      a.equal(id,gid);
      a.deepEqual(options,{getAsModel:false});
      return snapshot();
    }},
    require:name=>{
      a.equal(name,'WAWebGroupQueryJob');
      return {queryAndUpdateGroupMetadataById:async({id})=>{a.equal(id,gid);refreshed=true;}};
    },
  };
  try {
    m.client.pupPage={evaluate:async(fn,group)=>fn(group)};
    a.equal((await inspectGroupAdmin(m)).actor,'admin');
    a.equal(refreshed,true);
  } finally {
    if(previous===undefined) delete global.window;
    else global.window=previous;
  }
});

t('consultas simultâneas podem dividir só a leitura em andamento, sem preservar cargo antigo', async () => {
  const m=mock([member('51003@c.us',true)]);
  let calls=0;
  let role=true;
  m.client.pupPage={evaluate:async(_fn,id)=>{
    calls++;
    await new Promise(resolve=>setTimeout(resolve,10));
    return {id,participants:[member(phone,role)]};
  }};
  const first=await Promise.all([inspectGroupAdmin(m),inspectGroupAdmin(m)]);
  a.deepEqual(first.map(r=>r.actor),['admin','admin']);
  a.equal(calls,1);
  role=false;
  a.equal((await inspectGroupAdmin(m)).actor,'not-admin');
  a.equal(calls,2);
});

t('ban atualiza metadados quando autor é admin mas o cargo do bot está ausente', async () => {
  const m=mock([member(phone,true)]);
  const original=await m.getChat();
  original.removeParticipants=()=>a.fail('authorization must not remove anyone');
  let reads=0;
  m.client.pupPage={evaluate:async (_reader,group)=>{
    if (!group) return null; // self accessor unavailable; official contact fallback
    reads++;
    return {id:group,participants:[member(phone,true),member(selfLid,true)]};
  }};
  m.client.getContactLidAndPhone=async ids=>ids[0]===self?[{pn:self,lid:selfLid}]:[];
  const result=await inspectGroupAdmin(m,{checkBot:true,requireGroup:true});
  a.equal(result.actor,'admin');
  a.equal(result.bot,'admin');
  a.equal(result.chat,original);
  a.equal(reads,1);
  m.client.pupPage.evaluate=async (_reader,group)=>({id:group,participants:[member(phone,false),member(self,true)]});
  a.equal((await inspectGroupAdmin(m,{checkBot:true})).actor,'not-admin');
});

t('ban não transforma cargo do bot negado ou contraditório em autorização por refresh', async () => {
  for(const participants of [[member(phone,true),member(self,false)],
    [member(phone,true),member(self,true),member(self,false)]]) {
    const m=mock(participants);
    m.client.pupPage={evaluate:()=>a.fail('no refresh after bot denial')};
    const result=await inspectGroupAdmin(m,{checkBot:true});
    a.notEqual(result.bot,'admin');
  }
});

t('alvo do ban exige participante único e mapeamento oficial no mesmo grupo', async () => {
  const {resolveGroupMember}=require('../../src/js/adapters/whatsapp/odisseu-group-admin.cjs');
  const m=mock([member(phone,true),member(self,true),member(lid)]);
  m.client.getContactLidAndPhone=async ids=>ids[0]==='51009@c.us'?[{pn:'51009@c.us',lid}]:[];
  const verified=await inspectGroupAdmin(m,{checkBot:true});
  a.equal(await resolveGroupMember(m,verified,'51009@c.us'),lid);
  a.equal(await resolveGroupMember(m,verified,'9999@c.us'),null);
  a.equal(await resolveGroupMember(m,verified,gid),null);
  a.equal(await resolveGroupMember(m,{...verified,bot:'not-admin'},lid),null);
  a.equal(await resolveGroupMember({...m,from:'456@g.us'},verified,lid),null);
  a.equal(await resolveGroupMember(m,{...verified,participants:[member(lid),member(lid)]},lid),null);
});

t('status 200 precisa de confirmação posterior do grupo sem PN/LID do alvo', async () => {
  const {confirmGroupRemoval}=require('../../src/js/adapters/whatsapp/odisseu-group-admin.cjs');
  const m=mock([member(phone,true),member(self,true),member(lid)]);
  m.client.getContactLidAndPhone=async()=>[{pn:'51009@c.us',lid}];
  const verified=await inspectGroupAdmin(m,{checkBot:true});
  let entries=[member(phone,true),member(self,true),member('51009@c.us')];
  m.client.pupPage={evaluate:async(_fn,id)=>({id,participants:entries})};
  a.equal(await confirmGroupRemoval(m,verified,'51009@c.us',lid),false);
  entries=[member(phone,true),member(self,true)];
  a.equal(await confirmGroupRemoval(m,verified,'51009@c.us',lid),true);
  m.client.getContactLidAndPhone=async()=>[];
  a.equal(await confirmGroupRemoval(m,verified,'51009@c.us',lid),false);
});

t('ban reconhece o LID da própria sessão sem depender de consulta de contatos', async () => {
  const m=mock([member(phone,true),member(selfLid,true)]);
  m.client.getContactLidAndPhone=async()=>[];
  const previous=global.window;
  global.window={require:name=>{
    a.equal(name,'WAWebUserPrefsMeUser');
    return {getMaybeMePnUser:()=>({user:'51002',server:'c.us'}),
      getMaybeMeLidUser:()=>({_serialized:selfLid})};
  }};
  try {
    m.client.pupPage={evaluate:async(fn,...args)=>args.length ? null : fn()};
    const result=await inspectGroupAdmin(m,{checkBot:true,requireGroup:true});
    a.equal(result.actor,'admin');
    a.equal(result.bot,'admin');
  } finally {
    if(previous===undefined) delete global.window;
    else global.window=previous;
  }
});

t('ban mantém a negativa do bot e rejeita identidades próprias contraditórias ou de sessão trocada', async () => {
  const cases=[
    {entries:[member(phone,true),member(self,true),member(selfLid,false)],
     own:{pn:self,lid:selfLid}, expected:'unavailable'},
    {entries:[member(phone,true),member(self,false),member(selfLid,true)],
     own:{pn:self,lid:selfLid}, expected:'not-admin'},
    {entries:[member(phone,true),member(selfLid,true)],
     own:{pn:'59999@c.us',lid:selfLid}, expected:'unavailable'},
    {entries:[member(phone,true),member(selfLid,true)],
     own:{pn:self,lid:'90049@c.us'}, expected:'unavailable'},
    {entries:[member(phone,true),member(selfLid,false)],
     own:{pn:self,lid:selfLid}, expected:'not-admin'},
  ];
  for(const {entries,own,expected} of cases){
    const m=mock(entries,{resolve:async()=>[]});
    m.client.pupPage={evaluate:async(_fn,group)=>group?{id:group,participants:entries}:own};
    const result=await inspectGroupAdmin(m,{checkBot:true,requireGroup:true});
    a.equal(result.actor,'admin');
    a.equal(result.bot,expected);
  }
});

t('ban não usa identidades próprias para liberar autor comum e não adivinha aliases', async () => {
  const m=mock([member(phone,false),member(selfLid,true)]);
  m.client.pupPage={evaluate:()=>a.fail('actor denied before any bot query')};
  const result=await inspectGroupAdmin(m,{checkBot:true});
  a.equal(result.actor,'not-admin');
  a.equal(result.bot,'unavailable');
  const missing=mock([member(phone,true),member('51002@lid',true)],{resolve:async()=>[]});
  missing.client.pupPage={evaluate:async()=>null};
  a.equal((await inspectGroupAdmin(missing,{checkBot:true})).bot,'unavailable');
});
