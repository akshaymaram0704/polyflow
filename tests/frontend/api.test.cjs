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

test('research view distinguishes unavailable, improved and weaker saved evidence',()=>{
 const fs=require('node:fs'),vm=require('node:vm');
 const context={esc:v=>String(v??''),num:v=>String(v??'—'),date:v=>String(v??''),
   badge:v=>String(v),metrics:()=>'',table:()=>''};
 vm.createContext(context);
 vm.runInContext(fs.readFileSync(require.resolve('../../app/web/static/alpha.js'),'utf8'),context);
 const model={id:'test',category:'Sports',horizon:5,evaluation:{},features:[],coefficients:[],limitations:[]};
 assert.match(context.pilotReport(model),/has no saved baseline comparison/);
 assert.match(context.pilotReport({...model,baseline_comparison:{beats_both:true}}),/had lower error than both price baselines/);
 assert.match(context.pilotReport({...model,baseline_comparison:{beats_both:false}}),/did not beat both price baselines/);
});

test('research rendering preserves missing metrics and skips malformed plot points',()=>{
 const fs=require('node:fs'),vm=require('node:vm');
 const context={esc:v=>String(v??''),num:v=>String(v??'—'),date:v=>String(v??''),
   badge:v=>String(v),metrics:()=>'',table:(headers,rows)=>JSON.stringify(rows)};
 vm.createContext(context);
 vm.runInContext(fs.readFileSync(require.resolve('../../app/web/static/alpha.js'),'utf8'),context);
 const html=context.pilotReport({category:'Sports',horizon:5,evaluation:{test:{rmse:null}},
   features:null,coefficients:null,limitations:null,test_points:[null,{actual:0,predicted:Infinity}]});
 assert.match(html,/has no saved baseline comparison/);
 assert.match(html,/\["test","—","Not recorded","—","—","—"/);
 assert.doesNotMatch(html,/NaN|Infinity|<svg/);
});

test('research freshness distinguishes stopped historical tape from recent observations',()=>{
 const fs=require('node:fs'),vm=require('node:vm');
 const context={esc:v=>String(v??''),num:v=>String(v??'—'),date:v=>String(v??''),
   badge:v=>String(v),metrics:rows=>JSON.stringify(rows),table:()=>''};
 vm.createContext(context);
 vm.runInContext(fs.readFileSync(require.resolve('../../app/web/static/alpha.js'),'utf8'),context);
 const html=context.researchDataSummary({recorded_data:{samples:100,markets:3},
   sample_window:{status:'HISTORICAL DATA',recorder:{status:'STOPPED'}}});
 assert.match(html,/No new book sample has arrived within the last 30 seconds/);
 assert.match(html,/STOPPED/);
 assert.match(context.researchDataSummary({}),/No book samples have been recorded/);
 assert.match(context.researchDataSummary({sample_window:{status:'RECENT OBSERVATIONS'}}),/Recent stored samples are available/);
});

test('expired selected outcome is never silently replaced with another trade',async()=>{
 const fs=require('node:fs'),vm=require('node:vm');
 const context={location:{hash:'#/paper/expired'},title:(...x)=>x.join(' '),
   request:async path=>path==='/alpha/paper/markets'?{items:[{asset:'different'}]}:path==='/portfolio'?{setup_required:false}: {}};
 vm.createContext(context);vm.runInContext(fs.readFileSync(require.resolve('../../app/web/static/alpha.js'),'utf8'),context);
 const html=await context.paperPage();
 assert.match(html,/no longer in the current feed/);assert.doesNotMatch(html,/<form|value="different"/);
});

test('stale market cards cannot start trades and missing predictions remain absent',()=>{
 const fs=require('node:fs'),vm=require('node:vm');
 const context={esc:String,badge:String,num:String,price:String,pct:String,money:String};
 vm.createContext(context);vm.runInContext(fs.readFileSync(require.resolve('../../app/web/static/alpha.js'),'utf8'),context);
 const market={asset:'asset',title:'NBA game',outcome:'Home',ask:.5,bid:.49,fresh:false};
 assert.match(context.marketCard(market),/Waiting for fresh quote/);
 assert.doesNotMatch(context.marketCard(market),/href="#\/paper\//);
 assert.match(context.marketCard({...market,fresh:true}),/href="#\/paper\/asset"/);
});

test('NBA results distinguish outcome research from actionable picks',()=>{
 const fs=require('node:fs'),vm=require('node:vm');
 const context={esc:String,badge:String,num:String,date:String,table:(h,rows)=>JSON.stringify(rows)};
 vm.createContext(context);vm.runInContext(fs.readFileSync(require.resolve('../../app/web/static/alpha.js'),'utf8'),context);
 assert.match(context.nbaOutcomeReport(null),/No saved NBA evaluation/);
 const html=context.nbaOutcomeReport({outcome_report:{games:2450,teams:30,splits:{test:{model:{games:516,log_loss:0,brier:0},home_rate:{log_loss:.69}}}},limitations:[]});
 assert.match(html,/No live picks or wallet orders/);assert.match(html,/Historical holdout reused/);assert.match(html,/"0","0.69","0"/);
});
