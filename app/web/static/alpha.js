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
    researchDataSummary(r) +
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
        `${esc(m.category)} / ${m.horizon}s`,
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
  if(p.setup_required) return setupNotice();
  const selected=location.hash.split('/')[2];
  return title('User-directed experiment','Sports paper lab.','Choose an outcome, preview the current book, then explicitly submit a small paper trade. This is an execution experiment, not a validated model recommendation.')+
    `<div class="notice">${esc(r.note)} ${s.global_paused || p.policy.paused ? '<strong>Execution is paused.</strong> <a href="#/settings">Resume paper execution in Settings</a> before submitting.' : 'Paper execution is enabled.'}</div>`+
    `<section class="panel"><h2>Preview an experiment</h2>${r.items.length ? `<form id="paper-preview"><div class="form-grid"><label>Sports market and outcome<select name="asset" required>${r.items.map(x=>`<option value="${esc(x.asset)}" ${x.asset===selected?'selected':''}>${esc(x.title || x.market)} — ${esc(x.outcome)}</option>`).join('')}</select></label><label>Maximum spend including fees ($)<input name="budget" type="number" min="1" max="${p.policy.max_trade_usd}" step="1" value="${Math.min(10,p.policy.max_trade_usd)}" required></label></div><p><button class="primary">Preview fresh paper quote</button></p></form>` : '<p>No recently observed sports markets. Check feed health in Settings and retry.</p>'}<div id="paper-result" aria-live="polite"></div></section>`+
    `<section class="panel"><h2>Observed sports outcomes</h2>${table(['Market / outcome','Observed bid / ask','Research 5s move','Observation time'],r.items.map(x=>[`${esc(x.title)}<br>${esc(x.outcome)}`,`${price(x.bid)} / ${price(x.ask)}`,x.prediction.mean==null?esc(x.prediction.status):`${price(x.prediction.mean)} gross midpoint movement<br><small>Experimental; not net return</small>`,esc(date(x.observed_at))]))}<p class="muted">These are observed quotes. Preview and submission each request fresh official data. If a market is outside the pilot’s training range, the forecast is unavailable.</p></section>`;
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
  document.querySelector('#paper-result').innerHTML=`<div class="notice"><strong>${esc(q.side)} ${esc(q.outcome)} — ${esc(q.title)}</strong><p>${esc(q.note)}</p></div>${metrics([["Shares",num(f.shares,4)],["Estimated fill",price(f.price)],["Fees",money(f.fees)],[q.side==='BUY'?"Total spend":"Net proceeds",money(q.side==='BUY'?f.notional+f.fees:f.notional-f.fees)]])}<p>Hard ${q.side==='BUY'?'maximum':'minimum'} price: ${price(q.limit_price)} · expires ${esc(date(q.expires_at))}</p><p>Quote checked ${esc(date(q.quote_verified_at))}. Uses 10% of visible depth by default plus the account’s slippage buffer. Submission checks all current account limits.</p><button id="paper-submit" class="primary">${q.side==='BUY'?'Submit paper experiment':'Submit paper close'}</button> <a href="#/portfolio">Portfolio</a>`;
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
