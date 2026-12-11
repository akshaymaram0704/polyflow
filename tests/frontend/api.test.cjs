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

test('nightly paper report keeps pending P&L absent and labels settled ROI',()=>{
 const fs=require('node:fs'),vm=require('node:vm');
 const context={esc:v=>String(v??''),num:String,money:v=>'$'+v,pct:v=>String(v*100)+'%',price:String,date:String,
 metrics:rows=>JSON.stringify(rows),table:(h,rows)=>JSON.stringify(rows)};
 vm.createContext(context);vm.runInContext(fs.readFileSync(require.resolve('../../app/web/static/alpha.js'),'utf8'),context);
 const model={model:'Team model',bets:1,no_bets:0,missed_games:1,total_stake:10,pending_stake:10,realized_pnl:null,
 settled_roi:null,wins:0,losses:0,settled_bets:0,pending_bets:1,waiting_games:0,fees:.25,expected_games:2,
 games:[{game:{away_name:'Away',home_name:'Home',at:'2026-12-03T00:00:00Z'},outcome:'Home',cost:10,
 entry_price:.4,shares:24,fees:.25,status:'PENDING SETTLEMENT',pnl:null}]};
 model.bankroll={available_cash:280,pending_cost:20,equity_at_cost:300};
 const html=context.nbaNightlyReport({day:'2026-12-02',note:'Paper only',paper_plan:{initial_capital:300,entry_budget:20,minimum_stake:20,maximum_stake:100,review_after_days:7},models:[model]});
 assert.match(html,/No settled bets/);assert.match(html,/PENDING SETTLEMENT/);
 assert.match(html,/Return on settled stake/);assert.doesNotMatch(html,/\$null|NaN/);
 assert.match(html,/your paper portfolio is separate/);
 assert.match(html,/\$300 starting capital/);assert.match(html,/\$20 flat entries/);
 assert.match(html,/Current test cash/);assert.match(html,/no automatic switch to real money/);
});

test('weekly paper totals preserve pending status and show the exact test dates',()=>{
 const fs=require('node:fs'),vm=require('node:vm');
 const context={esc:String,num:String,money:v=>'$'+v,pct:v=>String(v*100)+'%',metrics:rows=>JSON.stringify(rows)};
 vm.createContext(context);vm.runInContext(fs.readFileSync(require.resolve('../../app/web/static/alpha.js'),'utf8'),context);
 const model={model:'Team model',realized_pnl:null,settled_roi:null,settled_stake:0,total_stake:20,
 pending_stake:20,pending_bets:1,bets:1,wins:0,losses:0,fees:.5,no_bets:0,missed_games:0,waiting_games:2,
 days:[{day:'2026-12-02',bets:1,wins:0,losses:0,realized_pnl:null,pending_stake:20}]};
 const html=context.nbaWeekReport({start:'2026-12-02',end:'2026-12-08',note:'Fees included',recorded_days:1,
 unrecorded_days:[],models:[model]});
 assert.match(html,/2026-12-02 to 2026-12-08/);assert.match(html,/No settled bets/);
 assert.match(html,/awaiting settlement/);assert.match(html,/\$20 pending/);
 assert.doesNotMatch(html,/\$null|NaN/);assert.equal(context.nbaWeekReport(null),'');
});

test('new NBA experiment never presents unfitted data collection as profitable picks',()=>{
 const fs=require('node:fs'),vm=require('node:vm');
 const context={esc:String,num:String,badge:String,money:v=>'$'+v,table:(h,rows)=>JSON.stringify(rows)};
 vm.createContext(context);vm.runInContext(fs.readFileSync(require.resolve('../../app/web/static/alpha.js'),'utf8'),context);
 const html=context.nbaMarketReport({status:'COLLECTING TRAINING DATA',trained:false,resolved_games:0,
  minimum_games:200,resolved_dates:0,minimum_dates:30,frozen_games:0,note:'Separate experiment'});
 assert.match(html,/No fitted model or new-model bets yet/);
 assert.match(html,/5–15 minutes/);assert.match(html,/Old unconfirmed games do not count/);
 const results=context.nbaOverallReport([{model:'New',wins:0,losses:0,pending_bets:0,
  bankroll:{realized_pnl:0,pending_cost:0}}]);
 assert.match(results,/No settled bets/);assert.doesNotMatch(results,/\$null|NaN/);
});
