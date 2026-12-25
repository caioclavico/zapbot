'use strict';

const fs = require('node:fs/promises');
const path = require('node:path');
const {createHmac} = require('node:crypto');

const GROUP = /^[0-9]+(?:-[0-9]+)?@g\.us$/;
const ID = /^[a-f0-9]{64}$/;
const YEAR = /^20[0-9]{2}$/;
const NAME = /^(20[0-9]{2})\.([a-f0-9]{64})\.([a-f0-9]{64})$/;

// Files are one marker per unordered pair, group and year. Identifiers are
// keyed hashes, scoped to the group; only counts leave this module.
function createMatchLedger({directory,key}) {
  if (typeof directory !== 'string' || !directory || !ID.test(key ?? '')) return null;
  const root = path.join(directory,'matches');
  const digest = (...values) => createHmac('sha256',Buffer.from(key,'hex'))
    .update(['retrospectiva-matches/v1',...values].join('\0')).digest('hex');
  const groupKey = group => digest('grupo',group);
  async function checkRoot(create) {
    if (create) await fs.mkdir(root,{mode:0o700,recursive:true});
    try {
      const d = await fs.lstat(root);
      if (!d.isDirectory() || (d.mode & 0o077)) throw new Error('invalid_match_directory');
      return true;
    } catch (e) {
      if (!create && e.code==='ENOENT') return false;
      throw e;
    }
  }
  async function record(group,year,pair) {
    if (!GROUP.test(group) || !YEAR.test(year) || !Array.isArray(pair) || pair.length!==2
        || !pair.every(x=>typeof x==='string'&&ID.test(x)) || pair[0]===pair[1]) return false;
    await checkRoot(true);
    const groupHash=groupKey(group);
    const name=[year,groupHash,digest('par',groupHash,...pair.slice().sort())].join('.');
    try { const file=await fs.open(path.join(root,name),'wx',0o600); await file.close(); return true; }
    catch(e) { if(e.code==='EEXIST') return false; throw e; }
  }
  async function total(group,year) {
    if (group != null && !GROUP.test(group)) throw new Error('invalid_group');
    if (year != null && !YEAR.test(year)) throw new Error('invalid_year');
    const byGroup=new Map();
    if (await checkRoot(false)) {
      for await (const dirent of await fs.opendir(root)) {
        const m=dirent.isFile() && NAME.exec(dirent.name);
        if (!m || (year != null && m[1]!==year)) continue;
        if (!byGroup.has(m[2])) byGroup.set(m[2],new Set());
        byGroup.get(m[2]).add(m[3]);
      }
    }
    return {total:[...byGroup.values()].reduce((n,p)=>n+p.size,0),
      ...(group == null ? {groups:[...byGroup.entries()].map(([hash,pairs])=>({
        reference:hash.slice(0,12),matches:pairs.size
      })).sort((a,b)=>b.matches-a.matches || a.reference.localeCompare(b.reference))} :
        {group:byGroup.get(groupKey(group))?.size ?? 0})};
  }
  return {record,total};
}

module.exports={createMatchLedger};
