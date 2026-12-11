/* Alpha views reuse the existing API client, escaping and account components. */
let opportunityPage = 0;
let opportunityHistory = false;
function opportunityTable(items) {
  return table(
    [
      "Market / outcome",
      "Strategy",
      "Net edge",
      "Examined execution",
      "Why / next step",
    ],
    items.map((o) => {
      const d = o.detail,
        e = d.edge || {};
      const x = o.explanation || {label:o.status,reason:d.reason||e.reason,next_step:"Inspect the decision audit."};
      return [
        `${esc(d.title || o.title || o.market.slice(0, 14))}<br><small>${esc(d.outcome || o.asset.slice(0, 12))}</small>`,
        `${esc(o.strategy.replaceAll("_", " "))}<br><small>Recorded action: ${esc(o.action)}</small>`,
        `${price(o.net_edge)} / share<br><small>${money(e.expected_profit)} estimated profit</small>`,
        `${o.strategy === "ARBITRAGE" ? (e.capital_required && e.shares ? price(e.capital_required / e.shares) : "—") : d.ask == null ? "—" : price(d.ask)} entry<br><small>${money(e.capital_required || e.capacity || d.capacity)} examined capital</small>`,
        `${badge(x.label)}<p>${esc(x.reason)}</p><small>${esc(x.next_step)}</small>${x.execution_paused ? '<p class="muted">Execution paused in this recorded evaluation.</p>' : ''}<details><summary>Decision audit · ${esc(date(o.at))}</summary><pre>${esc(JSON.stringify(d, null, 2))}</pre></details>${d.category==='Sports' && o.strategy==='SMART_MONEY_DIRECTIONAL' ? `<a href="#/paper/${esc(o.asset)}">Explore paper quote →</a>` : ''}`,
      ];
    }),
    "No fresh opportunities recorded. Check market-feed health; missing edge estimates remain unavailable.",
  );
}
async function alphaDashboard() {
  const [s, p, o] = await Promise.all([
    request("/alpha/status"),
    request("/portfolio"),
    request("/alpha/opportunities?limit=6"),
  ]);
  return (
    title(
      "Alpha + execution",
      "Observe. Evaluate. Execute.",
      "Real market observations. Simulated execution. Every opportunity must survive costs and portfolio risk.",
    ) +
    (p.setup_required
      ? setupNotice()
      : metrics([
          ["Portfolio equity", money(p.equity), p.valuation_status],
          ["Cash", money(p.cash)],
          ["Today's P&L", money(p.today_pnl)],
          ["Total P&L", money(p.total_pnl)],
          ["Drawdown", pct(p.drawdown)],
          ["Open exposure", money(p.capital_copying)],
        ])) +
    `<div class="notice"><strong>Start here:</strong> <a href="#/research">Inspect the trained model</a> → <a href="#/paper">Preview a sports paper experiment</a> → <a href="#/portfolio">Track or close the position</a>. No validated model recommendations yet.</div>` +
    `<div class="grid-two"><section class="panel"><h2>Market measurement</h2>${badge(s.feed.status)}<p>Official book verification: ${esc(s.rest_verification?.status || "WAITING")}</p><p>${num(s.counts.events, 0)} raw events · ${num(s.counts.samples, 0)} book samples</p><p>${s.coverage.market_limit} market target · ${s.coverage.sample_seconds}s sample interval</p><p class="muted">${esc(s.coverage.scope)}</p><a href="#/research">Coverage and measured latency →</a></section><section class="panel"><h2>Execution and model health</h2>${badge("PAPER ONLY")}<p>${p.setup_required ? "Initialize paper capital in Settings." : `${p.pending_orders} pending copy decisions · ${s.counts.orders} alpha orders recorded`}</p><p>${esc(s.profitability)}</p><p class="muted">Maker fill and adverse-selection models need forward observations. Unsupported estimates stay unavailable.</p></section></div>` +
    `<section class="panel"><h2>Current evaluations</h2>${opportunityTable(o.items)}<a href="#/opportunities">All opportunities →</a></section>`
  );
}
async function opportunitiesPage() {
  const o = await request(
    `/alpha/opportunities?offset=${opportunityPage * 40}&limit=40&current=${!opportunityHistory}`,
  );
  return (
    title(
      "Opportunity router",
      "Opportunities.",
      "Each row is a market evaluation. A missing model or no after-cost edge means no recommendation. Paper lab lets you test the execution workflow explicitly.",
    ) +
    `<div class="toolbar"><a class="button primary" href="#/paper">Open sports paper lab →</a><button data-opportunity-view="current" ${!opportunityHistory ? "disabled" : ""}>Current evaluations</button><button data-opportunity-view="history" ${opportunityHistory ? "disabled" : ""}>Decision history</button></div>` +
    opportunityTable(o.items) +
    `<div class="pagination"><button data-opportunity-page="-1" ${opportunityPage === 0 ? "disabled" : ""}>← Previous</button><span>${o.total} ${opportunityHistory ? "recorded" : "current"} evaluations</span><button data-opportunity-page="1" ${(opportunityPage + 1) * 40 >= o.total ? "disabled" : ""}>Next →</button></div>`
  );
}
async function researchPage() {
  const r = await request("/alpha/research");
  return (
    title(
      "Measurement and validation",
      "Research.",
      "Research estimates describe collected evidence. They do not establish future profits.",
    ) +
    `<div class="toolbar"><a class="button" href="#/traders">Trader research</a><a class="button" href="#/opportunities">Model decision history</a><a class="button" href="#/overview">System overview</a></div>` +
    `<div class="notice"><a href="#/nba">NBA current-season model and live odds comparison →</a></div>` +
    researchDataSummary(r) +
    nbaOutcomeReport(r.models.find(m=>m.name==="nba_outcome_baseline")) +
    pilotReport(r.models.find(m=>m.name==="markout_pilot")) +
    `<div class="notice">Profitability evidence: <strong>${esc(r.profitability)}</strong>. ${esc(r.warning)}</div>` +
    metrics([
      ["Source-to-receipt median", `${num(r.latency.ingestion_median, 3)} s`],
      ["Source-to-receipt p95", `${num(r.latency.ingestion_p95, 3)} s`],
      ["Persistence p95", `${num(r.latency.persistence_p95, 3)} s`],
      ["Latency sample", num(r.latency.sample_count, 0)],
    ]) +
    `<p class="muted">Measured from ${esc(date(r.sample_window?.first_received_at))} to ${esc(date(r.sample_window?.last_received_at))}, using up to 1,000 stored book samples. These are historical measurements when the feed has stopped. Initial snapshots can carry old source timestamps, so source-to-receipt age includes book age and is not pure network latency. Negative differences reflect source/local clock skew.</p>` +
    researchMarketCoverage(r.sample_window) +
    `<section class="panel"><h2>Model readiness</h2>${table(
      ["Model", "Status"],
      Object.entries(r.model_readiness).map(([n, s]) => [
        esc(n.replaceAll("_", " ")),
        badge(s),
      ]),
    )}<p>${esc(r.calibration_status)}</p></section>` +
    `<section class="panel"><h2>Trade-anchored markout coverage</h2><p class="muted">These labels measure outcomes after tracked trades. The price pilot uses separate book-to-book examples, counted in its training report above.</p>${table(
      ["Horizon", "Label status", "Observations", "Mean signed movement"],
      r.markout_coverage.map((m) => [
        m.horizon === -1 ? "Resolution" : `${m.horizon}s`,
        badge(m.status),
        num(m.count, 0),
        price(m.mean_signed_movement),
      ]),
      "No trade-anchored labels recorded. This does not mean the book recording or price pilot is empty.",
    )}</section>` +
    `<section class="panel"><h2>Maker-order observation</h2><p>Separate hypothetical orders. No account money is spent. Price touches alone do not establish fills.</p>${table(
      ["Observation status", "Count"],
      Object.entries(r.maker_observations).map(([s, n]) => [
        badge(s),
        num(n, 0),
      ]),
    )}</section>` +
    `<section class="panel"><h2>Versioned artifacts</h2>${table(
      ["Model", "Category / horizon", "State", "Created"],
      r.models.map((m) => [
        esc(m.name),
        `${esc(m.category)} / ${m.horizon===-1 ? "game outcome" : m.horizon+"s"}`,
        badge(m.status),
        esc(date(m.created_at)),
      ]),
      "No trained artifacts yet. Missing models abstain.",
    )}</section>`
  );
}
async function alphaTraders() {
  return (
    `<div class="toolbar"><a class="button" href="#/traders">Discovery</a><a class="button" href="#/my-traders">Tracked configurations</a></div><div class="notice">Wallets supply smart-money evidence. The alpha router controls new entries; legacy configurations and owned-position exits are retained.</div>` +
    (await discover())
  );
}
async function alphaTrader(wallet) {
  const [html, r] = await Promise.all([
    trader(wallet),
    request(`/alpha/traders/${wallet}`),
  ]);
  return (
    html +
    `<section class="panel"><h2>Category × horizon evidence</h2><p>${badge(r.status)} · Timing scores use grouped future markouts. Closed-return scores reuse historical Quant evidence; they do not measure resolution accuracy or timing skill.</p>${table(
      [
        "Category",
        "Horizon",
        "Markets",
        "Mean markout",
        "Evidence score",
        "Evidence",
      ],
      r.items.map((x) => [
        esc(x.category),
        x.horizon === -2
          ? "Closed returns"
          : x.horizon === -1
            ? "Resolution"
            : `${x.horizon}s`,
        num(x.evidence.independent_market_groups, 0),
        price(x.evidence.mean),
        num(
          x.evidence.information_edge_score ??
            x.evidence.resolution_evidence_score,
        ),
        badge(x.evidence.status),
      ]),
    )}</section>`
  );
}
async function alphaActivity() {
  const [o, orders, legacy, fills] = await Promise.all([
    request("/alpha/opportunities?current=false&limit=30"),
    request("/alpha/orders"),
    activity(),
    request("/activity?filled_only=true&limit=30"),
  ]);
  return (
    title(
      "Decision journal",
      "Activity.",
      "Predictions, skips, paper orders and fills retain their original inputs and reasons.",
    ) +
    `<section class="panel"><h2>Recorded paper fills</h2>${activityTable(fills.items)}</section>` +
    `<details class="panel"><summary>Recent strategy evaluations and skips</summary>${opportunityTable(o.items)}</details>` +
    `<section class="panel"><h2>Alpha order lifecycle</h2>${table(
      ["Time", "Mode", "State", "Audit"],
      orders.items.map((o) => [
        esc(date(o.at)),
        esc(o.mode),
        badge(o.state),
        `<details><summary>Order transitions</summary><pre>${esc(JSON.stringify(o.detail, null, 2))}</pre></details>`,
      ]),
    )}</section><details class="panel"><summary>Ledger fills, copy history and exit activity</summary>${legacy}</details>`
  );
}
function bindAlpha() {
  document.querySelectorAll("[data-opportunity-view]").forEach(
    (b) =>
      (b.onclick = () => {
        opportunityHistory = b.dataset.opportunityView === "history";
        opportunityPage = 0;
        route();
      }),
  );
  document.querySelectorAll("[data-opportunity-page]").forEach(
    (b) =>
      (b.onclick = () => {
        opportunityPage = Math.max(
          0,
          opportunityPage + Number(b.dataset.opportunityPage),
        );
        route();
      }),
  );
}

async function alphaCopy(wallet) {
  return (
    `<div class="notice">This configuration controls wallet tracking and preserved copy exits. New entries are evaluated by the alpha router; saving this form does not bypass its model and risk checks.</div>` +
    (await copyTrader(wallet))
  );
}

let marketFilters={search:'',min_price:.12,max_price:.65,offset:0};
async function marketsPage(){
  const params=new URLSearchParams(marketFilters);
  const r=await request('/alpha/markets?'+params);
  return `<div class="notice"><a href="#/nba">NBA model: compare forecasts, current prices and player availability →</a></div>` + title('Live sports prices','Find a market.','Search, review the price, then try a paper trade. Model picks are not available yet.')+
    `<section class="panel"><form id="market-filters" class="form-grid"><label>Team, match or outcome<input name="search" type="search" placeholder="Search sports markets" value="${esc(marketFilters.search)}" maxlength="100"></label><label>Minimum price (¢)<input name="min_price" type="number" min="1" max="95" value="${Math.round(marketFilters.min_price*100)}" required></label><label>Maximum price (¢)<input name="max_price" type="number" min="1" max="95" value="${Math.round(marketFilters.max_price*100)}" required></label><button class="primary">Apply filters</button></form><p class="muted">Default range: 12–65¢, excluding near-certain favorites. Lower prices offer a larger payout if correct, but do not prove a better bet. Prices are market quotes, not the model’s win probabilities.</p></section>`+
    `<div class="toolbar"><span>${num(r.total,0)} matching outcomes · ${num(r.fresh_outcomes,0)} fresh outcomes in the observed universe</span><span class="muted">Updated ${esc(date(r.as_of))} · refreshes every ${r.refresh_seconds}s</span><button id="market-refresh">Refresh now</button></div>`+
    (!r.observed_outcomes ? '<div class="notice"><h2>Waiting for current sports quotes</h2><p>The market feed is starting or has stopped. This page will refresh automatically. <a href="#/settings">Check connection status</a>.</p></div>' : !r.items.length ? '<div class="notice">No outcomes match these filters. Try another team or a wider price range. <button id="market-reset">Reset filters</button></div>' : `<div class="market-grid">${r.items.map(marketCard).join('')}</div>`)+
    `<div class="pagination"><button data-market-page="-1" ${marketFilters.offset===0?'disabled':''}>Previous</button><span>${r.total ? marketFilters.offset+1:0}–${Math.min(marketFilters.offset+40,r.total)} of ${r.total}</span><button data-market-page="1" ${marketFilters.offset+40>=r.total?'disabled':''}>Next</button></div><p class="muted">${esc(r.scope)}. Sorted by quote freshness and spread, not predicted profit. Real-money wallet execution is not connected.</p>`;
}

function marketCard(m){
  return `<article class="panel market-card"><div class="market-card-top">${badge(m.quote_status)}<span class="muted">${m.quote_age_seconds==null?'Age unavailable':num(Math.max(0,m.quote_age_seconds),0)+'s old'}</span></div><h2>${esc(m.title)}</h2><p class="market-outcome">${esc(m.outcome)}</p><div class="market-price">${price(m.ask)} <small>buy price</small></div><dl class="quote-facts"><div><dt>Sell price</dt><dd>${price(m.bid)}</dd></div><div><dt>Spread</dt><dd>${price(m.spread)}</dd></div><div><dt>Break-even win rate</dt><dd>${m.breakeven_probability==null?'Check preview':pct(m.breakeven_probability)}</dd></div><div><dt>Profit per $1 if it pays $1/share</dt><dd>${m.profit_if_wins_per_dollar==null?'Check preview':money(m.profit_if_wins_per_dollar)}</dd></div></dl><p class="muted">${m.fee_per_share==null?'Preview will confirm current fees.':'Includes observed entry fee; before any exit costs.'} You can lose your full stake.</p><div class="actions">${m.fresh?`<a class="button primary" href="#/paper/${esc(m.asset)}">Review paper trade</a>`:'<button disabled>Waiting for fresh quote</button>'}${m.polymarket_url?`<a href="${esc(m.polymarket_url)}" target="_blank" rel="noopener noreferrer">View on Polymarket</a>`:''}</div></article>`;
}

function pilotReport(m) {
  if (!m) return '<div class="notice">No trained research pilot yet.</div>';
  const e=m.evaluation || {}, t=e.test || {};
  const points=(Array.isArray(m.test_points) ? m.test_points : []).filter(p=>p && Number.isFinite(p.actual) && Number.isFinite(p.predicted));
  const features=Array.isArray(m.features) ? m.features : [], coefficients=Array.isArray(m.coefficients) ? m.coefficients : [], limitations=Array.isArray(m.limitations) ? m.limitations : [];
  const comparison=m.baseline_comparison || {beats_both:null};
  const verdict=comparison.beats_both===true ? 'had lower error than both price baselines' : comparison.beats_both===false ? 'did not beat both price baselines' : 'has no saved baseline comparison';
  const cents=v=>num(Number.isFinite(v) ? v*100 : null,4);
  const splitRows=['train','validation','test'].filter(n=>e[n] && typeof e[n]==='object').map(n=>{const v=e[n];return [esc(n),num(v.observations,0),Number.isInteger(v.nonzero_moves) ? num(v.nonzero_moves,0) : 'Not recorded',cents(v.rmse),cents(v.zero_move_rmse),cents(v.mean_baseline_rmse),`${esc(date(v.start))} → ${esc(date(v.end))}`];});
  const movement=Number.isInteger(m.comparison?.nonzero_test_moves) ? `<p class="muted">${num(m.comparison.nonzero_test_moves,0)} of ${num(t.observations,0)} test observations had a nonzero price move. Sparse movement limits what this test can establish.</p>` : '';
  let plot='';
  if(points.length>1){
    const bound=Math.max(.001,...points.flatMap(p=>[Math.abs(p.actual),Math.abs(p.predicted)]));
    const line=k=>points.map((p,i)=>`${40+i*720/(points.length-1)},${115-p[k]/bound*85}`).join(' ');
    plot=`<svg viewBox="0 0 800 245" role="img" aria-label="Held-out price movement: observed in green, model forecast in blue."><line x1="40" y1="115" x2="760" y2="115" stroke="#536076"/><polyline points="${line('actual')}" fill="none" stroke="#77d5ae" stroke-width="2"/><polyline points="${line('predicted')}" fill="none" stroke="#80a8ff" stroke-width="2"/><text x="40" y="225" fill="currentColor">Observed (green) · Forecast (blue) · ordered test observations</text></svg>`;
  }
  return `<section class="panel"><h2>${esc(m.category)} research model · ${esc(m.horizon)}-second price movement</h2>${badge('RESEARCH PILOT')}<p>Ridge regression (alpha ${esc(m.hyperparameters?.alpha ?? 10)}) trained on recorded order-book features. The later test period ${verdict}. Automatic model trading stays disabled.</p>${metrics([["Training observations",num(e.train?.observations,0)],["Validation observations",num(e.validation?.observations,0)],["Test observations",num(t.observations,0)],["Test markets",num(t.markets,0)]])}${table(['Split','Observations','Nonzero moves','Model RMSE (¢)','No-move RMSE (¢)','Mean-baseline RMSE (¢)','Observed period'],splitRows,'Saved evaluation metrics are unavailable.')}<p class="muted">Lower RMSE is better. Chronological splits purge labels crossing boundaries; markets can repeat across splits. This is price-forecast testing, with no demonstrated net trading return.</p>${movement}${plot}${pilotDataCoverage(m.data_coverage)}<details><summary>Features, model version and limitations</summary><p>Model ${esc(m.id)}</p>${table(['Feature','Standardized coefficient'],features.map((n,i)=>[esc(String(n).replaceAll('_',' ')),num(coefficients[i],6)]))}<ul>${limitations.map(x=>`<li>${esc(x)}</li>`).join('')}</ul></details><a href="#/paper">Try the paper execution workflow →</a></section>`;
}

function researchDataSummary(r) {
  const w=r.sample_window || {}, d=r.recorded_data || {};
  const note=w.status==='RECENT OBSERVATIONS' ? 'Recent stored samples are available. Recorder state is reported separately.' : w.status==='HISTORICAL DATA' ? 'The stored tape is historical. No new book sample has arrived within the last 30 seconds.' : w.status==='CLOCK SKEW' ? 'The latest sample is ahead of the server clock. Freshness cannot be confirmed.' : 'No book samples have been recorded in this database.';
  return `<section class="panel"><h2>Recorded data and freshness</h2>${badge(w.status || 'NO OBSERVATIONS')}<p>${note}</p>${metrics([['Stored book samples',num(d.samples,0)],['Observed markets',num(d.markets,0)],['Last book sample',date(d.last_received_at)],['Recorder state',w.recorder?.status || 'NOT STARTED']])}<p class="muted">Recording period: ${esc(date(d.first_received_at))} → ${esc(date(d.last_received_at))}. Model split dates below describe the separate training dataset.</p>${w.recorder?.error ? `<p class="muted">Last recorder error: ${esc(w.recorder.error)}</p>` : ''}</section>`;
}

function researchMarketCoverage(w) {
  if(!w) return '';
  return `<section class="panel"><details><summary>Market activity in the measurement window</summary><p class="muted">${esc(w.scope)} Different prices on opposite outcomes do not count as price changes. This window can be quiet even when a game moves outside it.</p>${table(['Market','Samples','Outcomes observed','Outcomes with price changes'],(w.markets || []).map(m=>[esc(m.title),num(m.samples,0),num(m.outcomes,0),num(m.outcomes_with_price_changes,0)]))}</details></section>`;
}

function pilotDataCoverage(c) {
  if(!c || !Number.isInteger(c.total_samples)) return '';
  return `<details><summary>How recorded samples became training examples</summary>${table(['Dataset stage','Count'],[['Stored samples',num(c.total_samples,0)],['Source and freshness checks passed',num(c.samples_examined,0)],['Overlapping horizons excluded',num(c.overlapping_horizons,0)],['Missing or late future quotes',num((c.no_future_quote || 0)+(c.late_future_quote || 0),0)],['Connection changes excluded',num(c.connection_changes,0)],['Eligible examples before split purge',num(c.examples,0)]])}<p class="muted">Future quotes must come from the same outcome and connection, 5–6 seconds after the feature sample. Rejected or uncovered observations are not filled with assumed prices.</p></details>`;
}

async function paperPage(){
  const [r,p,s]=await Promise.all([request('/alpha/paper/markets'),request('/portfolio'),request('/status')]);
  if(p.setup_required) return title('Paper trading','Start your practice portfolio.','No deposit or wallet is needed. This simulated balance is stored on this server.')+`<section class="panel"><form id="setup"><label>Starting paper balance ($)<input name="capital" type="number" min="10" max="1000000" value="1000" required></label><p><button class="primary">Create paper portfolio</button></p><p id="form-error" class="inline-error"></p></form><a href="#/">Back to markets</a></section>`;
  const selected=location.hash.split('/')[2];
  if(selected && !r.items.some(x=>x.asset===selected)) return title('Quote unavailable','This outcome is no longer in the current feed.','Return to markets for a fresh quote. Your selected outcome has not been replaced with a different trade.')+'<a class="button" href="#/">Back to markets</a>';
  return title('Paper trade','Review your trade.','Choose an outcome and amount. Preview checks the current price and fees; you confirm before anything enters your paper portfolio.')+
    '<div class="toolbar"><a class="button" href="#/">Back to markets</a><a class="button" href="#/portfolio">My portfolio</a></div>'+
    `<div class="notice">${esc(r.note)} ${!s.manual_paper_enabled ? '<strong>Paper execution is disabled on this server.</strong>' : s.global_paused || p.policy.paused ? '<strong>Execution is paused.</strong> <a href="#/settings">Resume paper execution in Settings</a> before submitting.' : 'Paper execution is enabled.'}</div>`+
    `<section class="panel"><h2>Preview an experiment</h2>${r.items.length ? `<form id="paper-preview"><div class="form-grid"><label>Sports market and outcome<select name="asset" required>${r.items.map(x=>`<option value="${esc(x.asset)}" ${x.asset===selected?'selected':''}>${esc(x.title || x.market)} — ${esc(x.outcome)}</option>`).join('')}</select></label><label>Maximum spend including fees ($)<input name="budget" type="number" min="1" max="${p.policy.max_trade_usd}" step="1" value="${Math.min(10,p.policy.max_trade_usd)}" required></label></div><p><button class="primary">Preview fresh paper quote</button></p></form>` : '<p>No recently observed sports markets. Check feed health in Settings and retry.</p>'}<div id="paper-result" aria-live="polite"></div></section>`+
    `<details><summary>Other observed sports outcomes</summary>${table(['Market / outcome','Observed bid / ask','Observation time'],r.items.map(x=>[`${esc(x.title)}<br>${esc(x.outcome)}`,`${price(x.bid)} / ${price(x.ask)}`,esc(date(x.observed_at))]))}<p class="muted">Preview and confirmation each check the official quote. The NBA model is experimental; the separate price model predicts short-term price changes. Neither is a validated trading recommendation.</p></details>`;
}

async function paperClosePage(){
  const id=Number(location.hash.split('/')[2]);
  const p=await request('/portfolio');
  const position=p.positions?.find(x=>x.id===id && x.wallet==='alpha:paper-lab');
  if(!position) return title('Paper exit','Position unavailable.','This experiment may already be closed.')+'<a href="#/portfolio">Return to Portfolio</a>';
  return title('Manual experiment exit','Close paper position.',`${position.title} — ${position.outcome}`)+
    `<section class="panel"><p>${num(position.shares,4)} shares · ${money(position.cost)} cost including fees · ${money(position.unrealized_pnl)} observed unrealized P&L</p><form id="paper-preview" data-position="${id}"><button class="primary">Preview close at current bid</button></form><div id="paper-result" aria-live="polite"></div><p class="muted">Execution is bounded by the observed bid depth and fees. Any unfilled shares remain in Portfolio.</p></section>`;
}

function showPaperPreview(q){
  const f=q.fill;
  const spend=f.notional+f.fees;
  const payoff=q.side==='BUY'?`<div class="notice"><p>If this outcome settles at $1/share: <strong>${money(f.shares-spend)} profit</strong>. If it settles at $0: <strong>${money(spend)} loss</strong>.</p><p>Break-even probability including entry fees: ${pct(spend/f.shares)}. This is the probability you would need, not a model prediction. Selling early has a different payout and may incur exit fees.</p></div>`:'';
  document.querySelector('#paper-result').innerHTML=`<div class="notice"><strong>${esc(q.side)} ${esc(q.outcome)} — ${esc(q.title)}</strong><p>${esc(q.note)}</p></div>${metrics([["Shares",num(f.shares,4)],["Estimated fill",price(f.price)],["Fees",money(f.fees)],[q.side==='BUY'?"Total spend":"Net proceeds",money(q.side==='BUY'?f.notional+f.fees:f.notional-f.fees)]])}<p>Hard ${q.side==='BUY'?'maximum':'minimum'} price: ${price(q.limit_price)} · expires ${esc(date(q.expires_at))}</p><p>Quote checked ${esc(date(q.quote_verified_at))}. Uses 10% of visible depth by default plus the account’s slippage buffer. Submission checks all current account limits.</p><button id="paper-submit" class="primary">${q.side==='BUY'?'Submit paper experiment':'Submit paper close'}</button> <a href="#/portfolio">Portfolio</a>`;
  document.querySelector('#paper-submit').insertAdjacentHTML('beforebegin',payoff);
  document.querySelector('#paper-submit').onclick=async function(){
    this.disabled=true;pageBusy=true;
    try{
      const r=await write('/alpha/paper/submit',{ticket_id:q.id});
      const filled=!!r.fill || r.state==='FILLED';
      document.querySelector('#paper-result').innerHTML=`<div class="${filled?'notice':'error-box'}"><h3>${filled?'Paper fill recorded':esc(r.state)}</h3><p>${r.fill?`${num(r.fill.shares,4)} shares at ${price(r.fill.price)} · ${money(r.fill.fees)} fees${q.side==='SELL'?` · ${money(r.realized_pnl)} realized P&L`:''}`:esc(r.reason || (r.duplicate?'This preview has already been processed.':'Request a new preview to retry.'))}</p>${r.partial?'<p>Partial fill retained. Unfilled remainder cancelled.</p>':''}<a class="button" href="#/portfolio">View Portfolio →</a> <a href="#/activity">View audit</a></div>`;
      await refreshStatus();
    }catch(e){document.querySelector('#paper-result').insertAdjacentHTML('beforeend',`<p class="error-box">${esc(e.message)}</p>`);this.disabled=false;}
    finally{pageBusy=false;}
  };
}
const originalBindAlpha=bindAlpha;
bindAlpha=function(){
  originalBindAlpha();
  const filters=document.querySelector('#market-filters');
  if(filters) filters.onsubmit=async e=>{e.preventDefault();const f=new FormData(filters);const min=Number(f.get('min_price'))/100,max=Number(f.get('max_price'))/100;if(min>max){toast('Minimum price must be below maximum price');return;}marketFilters={search:f.get('search'),min_price:min,max_price:max,offset:0};await route();};
  document.querySelector('#nba-refresh')?.addEventListener('click',()=>route());
  document.querySelector('#market-refresh')?.addEventListener('click',()=>route());
  document.querySelector('#market-reset')?.addEventListener('click',()=>{marketFilters={search:'',min_price:.12,max_price:.65,offset:0};route();});
  document.querySelectorAll('[data-market-page]').forEach(b=>b.onclick=()=>{marketFilters.offset=Math.max(0,marketFilters.offset+40*Number(b.dataset.marketPage));route();});
  const form=document.querySelector('#paper-preview');
  if(form) form.onsubmit=async e=>{
    e.preventDefault();pageBusy=true;
    const button=form.querySelector('button');button.disabled=true;
    document.querySelector('#paper-result').innerHTML='<p role="status">Checking the official market, current fee schedule and order book…</p>';
    try{
      const f=new FormData(form);
      const body=form.dataset.position?{position_id:Number(form.dataset.position)}:{asset:f.get('asset'),budget:Number(f.get('budget'))};
      showPaperPreview(await write('/alpha/paper/preview',body));
    }catch(e){document.querySelector('#paper-result').innerHTML=`<div class="error-box">${esc(e.message)}</div>`;}
    finally{button.disabled=false;pageBusy=false;}
  };
};


function nbaOutcomeReport(m){
  if(!m?.outcome_report?.splits) return '<section class="panel"><h2>NBA game-outcome model</h2><p>No saved NBA evaluation yet. Price-movement forecasts below are a separate research target.</p></section>';
  const r=m.outcome_report;
  return `<section class="panel"><h2>NBA game-outcome baseline</h2>${badge('RESEARCH ONLY')}<p>Predicts the home team winning from prior game results and home advantage. ${num(r.games,0)} historical games across ${num(r.teams,0)} NBA teams. No live picks or wallet orders use this baseline.</p>${table(['Period','Games','Model log loss','Home-rate baseline','Model Brier score'],['train','validation','test'].filter(n=>r.splits[n]?.model).map(n=>{const s=r.splits[n];return [esc(n),num(s.model.games,0),num(s.model.log_loss,4),num(s.home_rate?.log_loss,4),num(s.model.brier,4)];}))}<p class="muted">Lower log loss and Brier score are better. The baseline is a fixed home-win rate from training. Neither score establishes profitability or superiority to market prices.</p><p>Historical test: ${esc(date(r.splits.test?.start))} to ${esc(date(r.splits.test?.end))}. Elo K ${num(r.chosen?.k,0)}, home advantage ${num(r.chosen?.home_advantage,0)}.</p><p class="notice">Historical holdout reused after excluding All-Star games. A new prospective test against executable Polymarket odds, fees and slippage is still required.</p><details><summary>Data and model limitations</summary><ul>${(m.limitations||[]).map(x=>`<li>${esc(x)}</li>`).join('')}</ul></details></section>`;
}


async function nbaPage(){
  const r=await request('/alpha/nba'), e=r.evaluation, f=r.forward, a=r.availability_evaluation, af=r.availability_forward;
  return title('NBA research','NBA model and live odds.','Compare the model with the price you would actually pay. These are research estimates, not validated picks.')+
    `<div class="notice"><strong>No validated picks yet.</strong> ${esc(r.note)}<br>Collector: ${esc(r.health.status)} · Updated ${esc(date(r.at))} · <button id="nba-refresh">Refresh comparisons</button>${r.health.error ? `<p class="inline-error">${esc(r.health.error)}</p>` : ''}</div>`+
    `<section class="panel"><h2>Recording health</h2><p>NBA process: ${esc(r.recorder?.status || 'UNKNOWN')} · latest successful collection: ${esc(date(r.continuity?.last_success_at))}.</p>${r.recorder?.last_restart_reason ? '<p>Last automatic recovery: '+esc(r.recorder.last_restart_reason)+'.</p>' : ''}${r.continuity?.active_gap ? '<p class="inline-error">Collection interrupted: '+esc(r.continuity.active_gap.reason)+'. Pregame windows may be missed until fresh data returns.</p>' : ''}<p>Collection needs an online host. Saved bets survive restarts; missed entry windows are never backfilled.</p></section>`+
    nbaOverallReport(r.overall)+nbaMarketReport(r.market_challenger)+nbaWeekReport(r.weekly)+(r.nightly || []).map(n=>nbaNightlyReport(n)).join('')+
    metrics([['Current-season test',num(e.challenger.games,0)+' games'],['Model log loss',num(e.challenger.log_loss,3),'Lower is better; Elo '+num(e.fixed_elo.log_loss,3)],['Forward games settled',num(f.settled_games,0)+' / '+num(f.frozen_games,0)],['After-fee forward P&L',f.settled_games ? money(f.pnl) : 'Awaiting results']])+
    `<details class="panel"><summary>What the model knows and what still needs testing</summary><p>Uses team strength, recent scoring margin and rest. Trained on 2024–26 results, then tested on separate 2026–27 games. The team model has no injury adjustment. A separate availability challenger is shown below; confirmed starter combinations are not yet trained features.</p><p>The 95% date-block interval for improvement over Elo is ${num(e.date_block_interval[0],3)} to ${num(e.date_block_interval[1],3)} log-loss units. It includes zero; superiority is not established.</p><p>The original models freeze 15–30 minutes before tipoff; the new confirmed-lineup experiment uses 5–15 minutes. Quotes include observed taker fees, depth and a slippage buffer. No simulated positions are opened in your account by this test. At least 200 settled games, calibration checks, and validated player-availability inputs are prerequisites for a promotion review.</p><p>ESPN injury context refreshes every five minutes. Official reports retain their publication time and expire after an hour. The worker attempts the public NBA index every five minutes; blocked requests are shown below. Player-role data refreshes every six hours and expires after 36 hours. Confirmation requires an explicit provider confirmation before tipoff; late scratches remain possible.</p></details>`+
    `<section class="panel"><h2>Injury and availability challenger</h2>${badge('EXPERIMENTAL')}<p>Learned from ${num(a.training_games,0)} games using injury-report status and players’ prior minutes and scoring. On ${num(a.eligible_test_games,0)} matched current-season games, log loss was ${num(a.challenger.log_loss,4)} versus ${num(a.paired_baseline.log_loss,4)} for the team-only baseline; lower is better. This first version did not improve the result.</p><p>These season outcomes were already reviewed, so this is an exploratory comparison. The 95% interval for improvement is ${num(a.date_block_interval[0],4)} to ${num(a.date_block_interval[1],4)}. No profitability claim follows from this test.</p><p>Live challenger inputs available: ${num(r.challenger_available,0)} / ${num(r.games.length,0)} games. Its separate forward record: ${num(af.settled_games,0)} settled / ${num(af.frozen_games,0)} frozen; after-fee P&amp;L ${af.settled_games ? money(af.pnl) : 'awaiting results'}.</p><p>Lineup provider: RotoWire, refreshed every minute. Expected lineups are projections. Official report refresh: ${esc(r.official_refresh?.status || 'UNKNOWN')}${r.official_refresh?.status === 'UNAVAILABLE' ? ' — automatic access failed; the last verified report expires after one hour' : ''}.${r.lineup_error ? ' Lineup source unavailable: '+esc(r.lineup_error) : ''}</p></section>`+
    (r.games.length ? r.games.map(g=>nbaGameCard(g)).join('') : '<p class="empty">No upcoming NBA comparisons are available. The collector may be disabled, waiting for data, or there may be no remaining games today.</p>');
}
function nbaOverallReport(models){
  if(!models) return '';
  return `<section class="panel"><h2>Current model results · all recorded dates</h2><p>Separate $300 paper experiments with $20 entries. Fees are included. Unsettled stakes are excluded from realized profit.</p>${table(['Model','Settled wins / losses','Realized net P&L','Still unsettled'],models.map(m=>[esc(m.model),num(m.wins,0)+' / '+num(m.losses,0),m.wins+m.losses ? money(m.bankroll.realized_pnl) : 'No settled bets',num(m.pending_bets,0)+' bets · '+money(m.bankroll.pending_cost)]))}</section>`;
}

function nbaMarketReport(m){
  if(!m) return '';
  return `<section class="panel"><h2>New experiment · market odds + confirmed lineups</h2>${badge(m.status)}<p>${esc(m.note)}</p><p><strong>${num(m.resolved_games,0)} / ${num(m.minimum_games,0)} usable resolved games · ${num(m.resolved_dates,0)} / ${num(m.minimum_dates,0)} game dates</strong>. ${num(m.frozen_games,0)} confirmed snapshots captured.</p><p>Captures 5–15 minutes before tipoff, after both starting fives are confirmed. Requires fresh official injury reports, verified player IDs and prior role data. Records expected minutes, rotation changes and recent versus longstanding absences.</p><p>${m.trained ? 'A fitted candidate is running a separate paper test; it is not approved for real money.' : 'No fitted model or new-model bets yet. Market probability is a control while valid training data accumulates. Old unconfirmed games do not count toward this dataset.'}</p></section>`;
}

function nbaWeekReport(w){
  if(!w) return '';
  return `<section class="panel"><h2>Seven-day paper test · ${esc(w.start)} to ${esc(w.end)}</h2><p>${esc(w.note)}</p><p>${num(w.recorded_days,0)} recorded dates. Each model is a separate $300 experiment.${w.unrecorded_days?.length ? ' No recorded slate for: '+w.unrecorded_days.map(esc).join(', ')+'.' : ''}</p>`+
    w.models.map(m=>`<div class="panel"><h3>${esc(m.model)}</h3>${metrics([
      ['Realized net P&L',m.realized_pnl == null ? 'No settled bets' : money(m.realized_pnl),num(m.wins,0)+' wins · '+num(m.losses,0)+' losses'],
      ['Return on settled stake',m.settled_roi == null ? '—' : pct(m.settled_roi),money(m.settled_stake)+' settled stake'],
      ['Total staked',money(m.total_stake),num(m.bets,0)+' paper bets · fees included '+money(m.fees)],
      ['Still pending',money(m.pending_stake),num(m.pending_bets,0)+' unsettled bets']
    ])}<p>${num(m.no_bets,0)} no-bet games · ${num(m.missed_games,0)} missed snapshots · ${num(m.waiting_games,0)} waiting for lock.</p><details><summary>Daily totals</summary><ul>${m.days.map(d=>`<li>${esc(d.day)}: ${num(d.bets,0)} bets · ${num(d.wins,0)} wins / ${num(d.losses,0)} losses · net ${d.realized_pnl == null ? 'awaiting settlement' : money(d.realized_pnl)} · ${money(d.pending_stake)} pending</li>`).join('')}</ul></details></div>`).join('')+'</section>';
}

function nbaNightlyReport(n){
  return `<section class="panel"><h2>Paper bet results · ${esc(n.day)}</h2><p>${esc(n.note)} Each experiment has its own pregame capture window. Research journal only; your paper portfolio is separate.</p>${n.paper_plan ? `<p><strong>Test plan: ${money(n.paper_plan.initial_capital)} starting capital per alternative model · ${money(n.paper_plan.entry_budget)} flat entries · ${money(n.paper_plan.minimum_stake)}–${money(n.paper_plan.maximum_stake)} allowed stake range.</strong> Model bankrolls are separate comparisons; do not combine their bets. Review after ${num(n.paper_plan.review_after_days,0)} days; no automatic switch to real money.</p>` : ''}`+
    n.models.map(m=>`<div class="panel"><h3>${esc(m.model)}</h3><p>Capture: ${num(m.window_minutes?.[0] ?? 15,0)}–${num(m.window_minutes?.[1] ?? 30,0)} minutes before tipoff.</p>${m.bankroll ? `<p>Current test cash: <strong>${money(m.bankroll.available_cash)}</strong> · committed to unsettled bets: ${money(m.bankroll.pending_cost)} · equity at entry cost: ${money(m.bankroll.equity_at_cost)}. Cash carries across nights.</p>` : ''}${metrics([
      ['Bets locked',num(m.bets,0),num(m.no_bets,0)+' no-bet games · '+num(m.missed_games,0)+' missed snapshots'],
      ['Simulated stake',money(m.total_stake),money(m.pending_stake)+' still pending'],
      ['Realized net P&L',m.realized_pnl == null ? 'No settled bets' : money(m.realized_pnl),num(m.wins,0)+' wins · '+num(m.losses,0)+' losses'],
      ['Return on settled stake',m.settled_roi == null ? '—' : pct(m.settled_roi),num(m.settled_bets,0)+' settled · '+num(m.pending_bets,0)+' pending']
    ])}<p>${num(m.waiting_games,0)} games awaiting the lock window. Entry fees included: ${money(m.fees)}.${m.missed_games ? ' Missing snapshots are excluded from profit and remain visible below.' : ''}</p><details><summary>Game-by-game bets and results (${num(m.expected_games,0)} games)</summary><div class="nba-nightly">${table(['Game / tipoff','Locked pick','Entry / stake','Status','Realized net P&L'],m.games.map(g=>[
      esc(g.game.away_name)+' at '+esc(g.game.home_name)+'<br><small>'+esc(date(g.game.at))+'</small>',
      esc(g.outcome || '—')+(g.frozen_at ? '<br><small>Locked '+esc(date(g.frozen_at))+'</small>' : ''),
      g.cost == null ? '—' : price(g.entry_price)+' / '+money(g.cost)+'<br><small>'+num(g.shares,3)+' shares · fees '+money(g.fees)+'</small>',
      esc(g.status)+(g.reason ? '<br><small>'+esc(g.reason)+'</small>' : '')+(g.winner ? '<br><small>Winner: '+esc(g.winner)+'</small>' : ''),
      g.pnl == null ? '—' : money(g.pnl)
    ]))}</div></details></div>`).join('')+'</section>';
}

function nbaMarketGame(m){
  if(!m) return '';
  return `<details class="panel nba-challenger"><summary>New market + lineup experiment · ${esc(m.status || 'UNAVAILABLE')}</summary><p>${esc(m.reason || (m.trained ? 'Separate paper-only candidate.' : 'Collecting confirmed training data; no learned picks yet.'))}</p>${m.outcomes?.length ? table(['Outcome',m.trained ? 'New model estimate' : 'Market-only control','Break-even after costs'],m.outcomes.map(o=>[esc(o.outcome),pct(o.probability),price(o.break_even)])) : ''}<p>Capture window: 5–15 minutes before tipoff. Both lineups, fresh official reports and verified prior player roles are required.</p></details>`;
}

function nbaGameCard(g){
  const a=g.availability || {}, official=a.official_source || {}, c=g.challenger || {};
  const challenger=`<details class="nba-challenger"><summary>Experimental availability forecast ${c.home_probability == null ? '· unavailable' : '· '+pct(c.home_probability)+' home win'}</summary><p>${esc(c.reason || c.status || 'Awaiting inputs')}. This challenger did not outperform its paired baseline and is not a validated pick.</p>${(c.outcomes || []).length ? table(['Outcome','Challenger win estimate','Break-even after costs','Conditional return on $'+num(g.outcomes?.[0]?.entry_budget ?? 10,0)],c.outcomes.map(o=>[esc(o.outcome),pct(o.probability),price(o.break_even)+'<br><small><span data-nba-quote data-nba-expiry="'+Math.min(Date.parse(o.quoted_at)+45000,Date.parse(g.game.at))+'">'+(o.fresh?'Recent quote':'Quote expired')+'</span></small>',money(o.conditional_profit)])) : ''}<p>Report used: ${esc(date(c.inputs?.official_source?.published_at))}. Input cutoff: ${esc(date(c.inputs?.cutoff))}. Forecasts use reports published before the 30-minute pregame cutoff.</p></details>`;
  const injury=(a.teams || []).map(t=>`<h4>${esc(t.team)}</h4><p>Official report: ${esc(t.official?.status || 'UNKNOWN')}${official.published_at && Date.now()-Date.parse(official.published_at)>3600000 ? ' (stale)' : ''} · Lineup: <span data-nba-lineup-expiry="${Math.min(Date.parse(a.lineup_source?.received_at)+300000,Date.parse(g.game.at))}">${esc(t.lineup_status)}</span></p><p>${(t.starters || []).map(esc).join(' · ') || 'No usable starters supplied.'}${t.first_confirmed_at ? '<br>First observed confirmation: '+esc(date(t.first_confirmed_at)) : ''}${t.lineup_conflicts?.length ? '<br>Conflict with official Out status: '+t.lineup_conflicts.map(esc).join(', ') : ''}</p>${t.official?.players?.length ? table(['Player','Official status'],t.official.players.map(p=>[esc(p.name),esc(p.status)])) : ''}<details><summary>ESPN availability context (${(t.injuries || []).length} listed)</summary>${table(['Player','Status / updated','Source detail'],(t.injuries || []).map(p=>[esc(p.name),esc(p.status)+'<br><small>'+esc(date(p.reported_at))+'</small>',esc(p.detail || '')]),'No entries in this source; this does not confirm a healthy roster.')}</details>`).join('');
  return `<section class="panel nba-game"><h2>${esc(g.game.away_name)} at ${esc(g.game.home_name)}</h2><p>${esc(date(g.game.at))} · ${badge('RESEARCH ONLY')}</p>${g.error ? `<p class="inline-error">Comparison unavailable: ${esc(g.error)}</p>` : table(['Outcome','Team-model win estimate','Buy price / break-even','Conditional return on $'+num(g.outcomes?.[0]?.entry_budget ?? 10,0),'Next step'],g.outcomes.map(o=>[esc(o.outcome),pct(o.probability),price(o.ask)+' / '+price(o.break_even)+'<br><small>'+'<span data-nba-quote data-nba-expiry="'+Math.min(Date.parse(o.quoted_at)+45000,Date.parse(g.game.at))+'">'+(o.fresh?'Recent quote':'Quote expired')+'</span>'+' · '+esc(date(o.quoted_at))+'</small>',money(o.conditional_profit)+'<br><small>'+price(o.conditional_edge)+' per share after fees</small>',(o.fresh && !g.error ? '<a data-nba-trade data-nba-expiry="'+Math.min(Date.parse(o.quoted_at)+45000,Date.parse(g.game.at))+'" href="#/paper/'+esc(o.asset)+'">Paper experiment →</a><br>' : '')+'<small>'+esc(o.blockers.join('; ') || 'Cost threshold passes; model evidence still missing')+'</small>']))}<p class="muted">Break-even is total simulated cost ÷ shares. Conditional return assumes the model probability is correct and the contract settles at $1/$0; it is not a forecast of guaranteed profit.</p>${challenger}${nbaMarketGame(g.market_challenger)}<details><summary>Why this is not a pick · injuries and lineups</summary><ul>${g.blockers.map(x=>'<li>'+esc(x)+'</li>').join('')}</ul><p>Official report published ${esc(date(official.published_at))}${official.url ? ' · <a target="_blank" rel="noopener" href="'+esc(official.url)+'">NBA source</a>':''}. ESPN retrieved ${esc(date(a.injury_source?.received_at))}. Lineup source retrieved ${esc(date(a.lineup_source?.received_at))} · <a href="https://www.rotowire.com/basketball/nba-lineups.php" target="_blank" rel="noopener">RotoWire</a>.</p>${injury}</details>${g.url ? '<p><a target="_blank" rel="noopener" href="'+esc(g.url)+'">View matching Polymarket market ↗</a></p><details><summary>Contract settlement rules</summary><p>'+esc(g.rules)+'</p></details>':''}</section>`;
}

function expireNbaQuotes(){
  document.querySelectorAll('[data-nba-lineup-expiry]').forEach(el=>{if(Date.now()>Number(el.dataset.nbaLineupExpiry)) el.textContent='EXPIRED — refresh required';});
  document.querySelectorAll('[data-nba-expiry]').forEach(el=>{
    if(Date.now()>Number(el.dataset.nbaExpiry)){
      if(el.hasAttribute('data-nba-quote')) el.textContent='Quote expired';
      if(el.hasAttribute('data-nba-trade')){el.removeAttribute('href');el.setAttribute('aria-disabled','true');el.textContent='Refresh comparison';}
    }
  });
}
