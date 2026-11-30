const {test}=require('node:test');
const assert=require('node:assert/strict');
const {createApi}=require('../../app/web/static/api.js');
test('leaderboard actually calls API and expires cached results',async()=>{
 let now=0,calls=0;
 const api=createApi(async(url)=>{assert.equal(url,'/traders/leaderboard');calls++;return{ok:true,json:async()=>[{proxy_wallet:'real-db-row'}]};},()=>now);
 assert.equal((await api.cached('board','/traders/leaderboard'))[0].proxy_wallet,'real-db-row');
 await api.cached('board','/traders/leaderboard');assert.equal(calls,1);
 now=60001;await api.cached('board','/traders/leaderboard');assert.equal(calls,2);
});
test('API errors remain errors and can be retried',async()=>{
 let calls=0;
 const api=createApi(async()=>++calls===1?{ok:false,status:503,json:async()=>({detail:'Unavailable'})}:{ok:true,json:async()=>[]});
 await assert.rejects(api.cached('board','/traders/leaderboard'),/Unavailable/);
 assert.deepEqual(await api.cached('board','/traders/leaderboard'),[]);assert.equal(calls,2);
});
test('mutations check HTTP failures and token stays in headers',async()=>{
 const api=createApi(async(url,opts)=>{assert.equal(opts.headers.Authorization,'Bearer operator');return{ok:false,status:401,json:async()=>({})};});
 api.authorize('operator');await assert.rejects(api.request('/copy/pause-all',{method:'POST'}),/401/);
});
