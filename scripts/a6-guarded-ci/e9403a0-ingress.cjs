'use strict';
// Invoked locally inside the exact Node image after the official host receipt.
const fs = require('node:fs');
const path = require('node:path');
const { makePublisher } = require('./release-announcement-receipt.cjs');
const { makeControl } = require('./release-announcer-control.cjs');

async function main() {
  if (process.argv.length !== 2 || process.getuid() === 0) throw Error('invalid_invocation');
  const parts=[];let bytes=0;
  for await (const piece of process.stdin) {
    bytes+=piece.length;if(bytes>16384) throw Error('receipt_too_large');parts.push(piece);
  }
  return acceptApprovedReceipt(JSON.parse(Buffer.concat(parts).toString('utf8')));
}

async function acceptApprovedReceipt(inb) {
  const win=process.env.RELEASE_ANNOUNCEMENT_WINDOW_ID;
  const sha=process.env.RELEASE_ANNOUNCEMENT_IMAGE_SHA;
  const dir='/app/data/validated-release';
  const file=path.join(dir,(win||'')+'.intent.json');
  const controlPath=path.join(dir,'control.json');
  if (!/^[a-z0-9-]{4,63}$/.test(win||'') || !/^[a-f0-9]{40}$/.test(sha||'') ||
      process.env.RELEASE_ANNOUNCEMENT_INTENT_PATH!==file ||
      process.env.RELEASE_ANNOUNCEMENT_CONTROL_PATH!==controlPath ||
      process.env.RELEASE_ANNOUNCEMENT_GROUP_BATCH!=='true' ||
      process.env.RELEASE_ANNOUNCER_ENABLED!=='true') throw Error('not_bound_to_release');
  if (inb.plan?.windowId!==win || inb.plan?.imageSha!==sha ||
      inb.announcement?.release?.version!==require('../../package.json').version)
    throw Error('wrong_release');
  let observedDir;
  try { observedDir=fs.lstatSync(dir); } catch(e) {
    if(e.code==='ENOENT') return {status:'announcement-control-unavailable'};
    throw e;
  }
  if (!observedDir.isDirectory() || fs.realpathSync(dir)!==dir || (observedDir.mode&0o077) ||
      observedDir.uid!==process.getuid()) throw Error('invalid_release_directory');
  const control=makeControl(controlPath);
  let guard;
  try { guard=control.acquireGuard(); }
  catch(e) {
    if (e.code==='announcement_maintenance_active') return {status:'announcement-maintenance-active'};
    if (e.code==='announcement_recovery_pending') return {status:'announcement-recovery-pending'};
    throw e;
  }
  try {
    const state=control.status();
    if (state.state!=='open') return {status:'announcement-suspended'};
    if (state.publicationInFlight) return {status:'announcement-publication-inflight'};
    guard.check();
    const queue=makePublisher({plan:inb.plan,expectedPreview:inb.expectedPreview,
      approvalMessageId:inb.approvalMessageId,announcement:inb.announcement,file,deferMembership:true,
      approvedGroupIds:inb.approvedGroupIds,
      readJournal:async()=>inb.journal,readHold:async()=>inb.observedHold, observe:async()=>inb.live,
      verifyBackup:async()=>inb.backup});
    guard.check();
    return await queue(inb.report);
  } catch(e) {
    if(e.code==='control_missing') return {status:'announcement-control-unavailable'};
    throw e;
  } finally { guard.release(); }
}
module.exports = { acceptApprovedReceipt };
if (require.main===module) main().then(x=>console.log(JSON.stringify(x))).catch(()=>{
  console.error('release_intent_ingress_unavailable'); process.exitCode=2;
});
