'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(__dirname, '../..');

// Runtime ABI names still consumed by the signed supervisor or independently
// built legacy service. These interfaces may not contain a second implementation.
test('legacy ABI interfaces resolve to one canonical module', () => {
  const pairs = [
    ['pokemon-jvm-client.cjs','adapters/http/pokemon-jvm-client.cjs'],
    ['pokemon-jvm-media.cjs','presentation/pokemon/pokemon-jvm-media.cjs'],
    ['egg-cards.cjs','presentation/pokemon/egg-cards.cjs']
  ];
  for (const [old, canonical] of pairs) {
    const legacy = path.join(root,'scripts/lib',old);
    const target = path.join(root,'src/js',canonical);
    assert.equal(require(legacy), require(target));
    assert.match(fs.readFileSync(legacy,'utf8'), /^'use strict';\s*\/\/ Compatibility interface only;[^\n]*\nmodule\.exports = require\('[^']+'\);\s*$/);
  }
  assert.equal(require(path.join(root,'src/legacy/pokemon-service/runtime/egg-cards.cjs')),
               require(path.join(root,'src/js/presentation/pokemon/egg-cards.cjs')));
});

test('all application JS in the canonical source tree; only approved operational interfaces outside', () => {
  const operational = [
    'a6-maintenance.cjs','a6-shutdown.cjs','bootstrap-group-discovery.cjs','odisseu-release-info.cjs',
    'release-announcement-receipt.cjs','release-announcer-control.cjs','release-announcer.cjs','release-bootstrap.cjs',
    'release-confirmed-intent.cjs','release-group-membership.cjs','release-intent-ingress.cjs','release-runtime.cjs',
    'whatsapp-release-transport.cjs','whatsapp-startup.cjs',
    'egg-cards.cjs','pokemon-jvm-client.cjs','pokemon-jvm-media.cjs'
  ];
  const lib = fs.readdirSync(path.join(root,'scripts/lib'),{recursive:true,withFileTypes:true});
  assert.deepEqual(lib.filter(f=>f.isFile()).map(f=>f.name).sort(), operational.sort());
  assert.equal(fs.existsSync(path.join(root,'apps/odisseu-dashboard/admin.html')),false);
  for(const name of ['admin.html','public.html','dashboard.css','dashboard.js','odisseu-marca.svg']) {
    assert.ok(fs.existsSync(path.join(root,'src/js/dashboard/web',name)),name);
  }
  const canonical = fs.readdirSync(path.join(root,'src/js'),{recursive:true,withFileTypes:true});
  for (const entry of canonical.filter(f=>f.isFile()&&f.name.endsWith('.cjs'))) {
    const source = path.join(entry.parentPath || entry.path, entry.name);
    const text = fs.readFileSync(source,'utf8');
    for(const [, ref] of text.matchAll(/require\(['"](\.{1,2}\/[^'"]+)['"]\)/g)) {
      assert.ok(fs.existsSync(path.resolve(path.dirname(source),ref)),`${source} → ${ref}`);
    }
  }
});
