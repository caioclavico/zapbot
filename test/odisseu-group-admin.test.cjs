'use strict';
const t = require('node:test');
const a = require('node:assert/strict');
const {inspectGroupAdmin} = require('../scripts/lib/odisseu-group-admin.cjs');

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
