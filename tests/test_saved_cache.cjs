const fs=require('fs');const vm=require('vm');const assert=require('assert/strict');
const script=fs.readFileSync('static/saved-readings-cache.js','utf8');
function environment(session='one',storage={}){
  const events={};const requests=[];const redirects=[];let now=1000;
  const sessionStorage=Object.assign(storage,{getItem(k){return this[k]??null},setItem(k,v){this[k]=v},removeItem(k){delete this[k]}});
  const sandbox={window:{},document:{currentScript:{dataset:{session}},addEventListener(e,fn){events[e]=fn},querySelectorAll(){return []},hidden:false},sessionStorage,location:{pathname:'/saved-readings',assign(p){redirects.push(p)}},AbortController,Date:class extends Date{static now(){return now}},setTimeout(){return 1},clearTimeout(){},fetch:(url,options)=>new Promise(resolve=>requests.push({url,options,resolve}))};
  vm.runInNewContext(script,sandbox);
  return {api:sandbox.window.CO2SavedCache,events,requests,redirects,storage:sessionStorage,tick(ms){now+=ms}};
}
const page={items:[{id:1,label:'Trial',reading:{co2_ppm:800}}],next_before:null};
function reply(request,data=page,status=200){request.resolve({ok:status===200,status,json:async()=>data})}
(async()=>{
  const e=environment();
  const a=e.api.prefetch();const b=e.api.prefetch();
  assert.equal(e.requests.length,1,'Preloading shares a pending request');
  assert.equal(e.requests[0].options.cache,'no-store','Never enable public HTTP caching');
  reply(e.requests[0]);await Promise.all([a,b]);
  assert.equal(e.api.read().items[0].id,1);
  await e.api.prefetch();assert.equal(e.requests.length,1,'A recent page needs no extra preload');
  e.tick(60001);assert.equal(e.api.read(),null,'Tab cache expires');
  const second=environment('second',e.storage);assert.equal(second.api.read(),null,'Another login cannot reuse private readings');
  second.events.DOMContentLoaded();assert.equal(e.storage['co2-saved-readings:one'],undefined);
  const stale=environment();const old=stale.api.refresh();stale.api.clear();reply(stale.requests[0]);await old;
  assert.equal(stale.api.read(),null,'A response started before saving cannot restore stale cached data');
  const expired=environment();const fail=expired.api.refresh();reply(expired.requests[0],{},401);await assert.rejects(fail);
  assert.deepEqual(expired.redirects,['/login']);
  console.log('Saved-list cache verified: preloading, expiry, login isolation, invalidation and 401 cleanup.');
})().catch(error=>{console.error(error);process.exitCode=1});
