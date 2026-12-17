// Exercise the actual dashboard script in a plain-HTTP browser-like context.
const fs=require('fs');
const vm=require('vm');
const assert=require('assert/strict');
const {randomFillSync}=require('crypto');
const html=fs.readFileSync('templates/index.html','utf8');
const script=html.match(/<script>([\s\S]*?)<\/script>/)[1].replace('{{ csrf_token()|tojson }}',JSON.stringify('test-csrf'));
const nodes=new Map();
function node(id){if(!nodes.has(id))nodes.set(id,{listeners:{},value:'',disabled:false,opened:0,closed:0,addEventListener(name,fn){this.listeners[name]=fn},showModal(){this.opened++},close(){this.closed++}});return nodes.get(id);}
const requests=[];
let succeed=false;
const context=vm.createContext({
  window:{},document:{getElementById:node,addEventListener(){}},
  crypto:{getRandomValues:randomFillSync},isSecureContext:false,
  setTimeout(){},console,
  fetch:async(url,options)=>{requests.push({url,body:JSON.parse(options.body),headers:options.headers});return {ok:succeed,status:succeed?201:503,json:async()=>({id:1})}},
  location:{assign(){throw Error('Unexpected sign-in redirect')}}
});
vm.runInContext(script,context);
vm.runInContext("latestSnapshot={id:42,time:'2026-12-17T00:00:00+00:00',co2_ppm:800}",context);
node('save-reading').listeners.click();
assert.equal(node('save-dialog').opened,1,'Plain HTTP opens the save dialog without crypto.randomUUID');
node('save-label').value='Trial A';
node('save-note').value='Sample';
(async()=>{
  await node('save-form').listeners.submit({preventDefault(){}});
  assert.equal(requests[0].body.reading_id,42);
  assert.match(requests[0].body.request_id,/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  assert.equal(requests[0].headers['X-CSRF-Token'],'test-csrf');
  assert.equal(node('save-submit').disabled,false);
  // Live readings may change; retry retains the frozen record and request ID.
  vm.runInContext('latestSnapshot={id:43}',context);
  succeed=true;
  await node('save-form').listeners.submit({preventDefault(){}});
  assert.equal(requests[1].body.reading_id,42);
  assert.equal(requests[1].body.request_id,requests[0].body.request_id);
  assert.equal(node('save-dialog').closed,1);
  assert.equal(node('save-reading').textContent,'Saved ✓');
  console.log('Save dialog works on plain HTTP; snapshot and retry ID stay unchanged.');
})().catch(error=>{console.error(error);process.exitCode=1});
