'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const root='../../docs/benchmarks/';
for(const file of ['pokemon-carga-30s.json','pokemon-carga-60s.json','pokemon-carga-ondas.json']){
  test('integridade de contagens e percentis '+file,()=>{
    const report=require(root+file);
    assert.equal(report.settings.users,80);
    assert.equal(report.settings.groups,20);
    assert(report.results.length>0);
    for(const r of report.results){
      assert.equal(r.offered,r.accepted+r.dropped);
      assert.equal(r.accepted,r.complete+Object.values(r.errors).reduce((a,b)=>a+b,0));
      assert.equal(r.latencyMs.n,r.accepted);
      assert(r.latencyMs.p50<=r.latencyMs.p95);
      assert(r.latencyMs.p95<=r.latencyMs.p99);
      assert(r.peakInFlight<=report.settings.maxPending);
      assert.equal(r.counts.messages,r.complete);
    }
  });
}
test('imagem offline tem 20 medições por cartão',()=>{
  const report=require(root+'pokemon-carga-imagens.json');
  for(const kind of ['hunt','trainer','raid']){
    assert.equal(report.results[kind].n,20);
    assert(report.results[kind].bytes>0);
    assert(report.results[kind].p50<=report.results[kind].p95);
    assert(report.results[kind].p95<=report.results[kind].p99);
  }
});
