'use strict';
const fs = require('node:fs');
const { spawnSync } = require('node:child_process');

const CONTROL = '/app/data/validated-release/control.json';
const DIR = '/run/odisseu-announcer-guard';
const LOCK = DIR + '/announcer-resume.lock';

function fail(code) {
  const error = new Error(code);
  error.code = code;
  throw error;
}
function absent(file) {
  try { fs.lstatSync(file); return false; }
  catch (error) { if (error.code === 'ENOENT') return true; throw error; }
}
function trust(stat, kind) {
  if (stat.uid !== 0 || (stat.mode & 0o022) !== 0 ||
      (kind === 'dir' ? !stat.isDirectory() : !stat.isFile() || stat.nlink !== 1)) {
    fail('announcement_guard_untrusted');
  }
}
function equal(a,b) { return a.ino === b.ino && a.dev === b.dev; }

function acquire(effectivePath) {
  if (effectivePath !== CONTROL) fail('announcement_control_path_invalid');
  const directory = fs.lstatSync(DIR);
  trust(directory,'dir');
  if (fs.realpathSync(DIR) !== DIR) fail('announcement_guard_untrusted');
  const fd = fs.openSync(LOCK, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW | fs.constants.O_NONBLOCK);
  let released = false;
  const release = () => { if (!released) { released = true; fs.closeSync(fd); } };
  try {
    const inode = fs.fstatSync(fd);
    trust(inode,'file');
    // fd 3 refers to Node's already-open description. Linux flock remains held
    // by Node after the helper exits, through the entire mutation or await.
    const result = spawnSync('/usr/bin/flock',['-x','-n','-E','74','3'],
                             {stdio:['pipe','pipe','pipe',fd],timeout:2000});
    if (result.status === 74) fail('announcement_maintenance_active');
    if (result.status !== 0 || result.error || result.signal) fail('announcement_guard_unavailable');
    const check = () => {
      const nowDir = fs.lstatSync(DIR), nowLock = fs.lstatSync(LOCK);
      trust(nowDir,'dir'); trust(nowLock,'file');
      if (released || !equal(directory,nowDir) || !equal(inode,nowLock)) fail('announcement_guard_changed');
      trust(fs.lstatSync(DIR+'/ready'),'file');
      if (!absent(DIR+'/recovery-pending')) fail('announcement_recovery_pending');
    };
    check();
    return {check,release};
  } catch (error) {
    release();
    throw error;
  }
}
module.exports = { CONTROL, acquire };
