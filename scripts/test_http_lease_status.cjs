const assert = require('node:assert/strict');
const {fetchJson} = require(process.argv[2]);
(async () => {
 for (const status of [401, 403, 404, 409, 503]) {
  let calls=0, retries=0;
  await assert.rejects(fetchJson('http://fixture.invalid/lease', {}, {
   fetch:async()=>{calls++;return new Response(JSON.stringify({detail:'Lease unavailable'}),{status});},
   wait:async()=>{retries++;}
  }),error=>error.status===status && error.message==='Lease unavailable');
  assert.equal(calls,1);assert.equal(retries,0);
 }
 await assert.rejects(fetchJson('http://fixture.invalid/lease', {}, {fetch:async()=>new Response('Not found',{status:404})}),error=>error.status===404);
 let calls=0;
 const result=await fetchJson('http://fixture.invalid/status',{}, {fetch:async()=>{if(++calls===1)throw Object.assign(new Error('connection reset'),{code:'ECONNRESET'});return new Response('{"ok":true}',{status:200});},wait:async()=>{}});
 assert.deepEqual(result,{ok:true});assert.equal(calls,2);
 console.log('HTTP status propagation and existing retry behavior passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
