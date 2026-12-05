/* PolyFlow copy product. All prices, scoring, decisions and accounting belong to the server. */
const api = createPolyFlowApi();
const $ = (s, root = document) => root.querySelector(s);
const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const money = (v) =>
  v == null
    ? "—"
    : new Intl.NumberFormat("en-US", {
        style: "currency",
        currency: "USD",
        maximumFractionDigits: 2,
      }).format(v);
const pct = (v) => (v == null ? "—" : `${(v * 100).toFixed(2)}%`);
const num = (v, n = 1) =>
  v == null
    ? "—"
    : Number(v).toLocaleString("en-US", { maximumFractionDigits: n });
const price = (v) => (v == null ? "—" : `${(v * 100).toFixed(2)}¢`);
const short = (w) => (w ? `${w.slice(0, 8)}…${w.slice(-6)}` : "—");
const date = (t) => (t ? new Date(t).toLocaleString() : "Not observed");
const sign = (v) => (v == null ? "" : v < 0 ? "negative" : "positive");
const badge = (s) =>
  `<span class="badge ${/ERROR|FAILED|HIGH RISK|EXPIRED/i.test(s) ? "error" : /PARTIAL|SYNC|WATCH|STALE|INSUFFICIENT|PAUSED|SKIP|UNAVAILABLE|RESEARCH|EXPERIMENT|NO NET|NOT VALIDATED|REFRESHING|NEEDED/i.test(s) ? "warn" : ""}">${esc(s)}</span>`;
let generation = 0,
  toastTimer,
  latestStatus,
  pageBusy = false;
const request = (url, options = {}) => api.request(`/product${url}`, options);
const write = (url, body, method = "POST") =>
  request(url, { method, body: JSON.stringify(body) });
function toast(text) {
  $("#toast").textContent = text;
  $("#toast").style.display = "block";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("#toast").style.display = "none"), 6000);
}
function title(k, h, p, action = "") {
  return `<div class="page-title"><div><span class="eyebrow">${esc(k)}</span><h1>${esc(h)}</h1><p class="intro">${esc(p)}</p></div>${action}</div>`;
}
function metrics(items) {
  return `<div class="metrics">${items.map(([label, value, note = "", cls = ""]) => `<div class="metric"><div class="metric-label">${esc(label)}</div><div class="metric-value ${cls}">${esc(value)}</div>${note ? `<small>${esc(note)}</small>` : ""}</div>`).join("")}</div>`;
}
function table(headers, rows, empty = "No observations yet.") {
  return `<div class="table-wrap"><table><thead><tr>${headers.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows.length ? rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("") : `<tr><td colspan="${headers.length}" class="empty">${esc(empty)}</td></tr>`}</tbody></table></div>`;
}
function chart(points, key, label, format = money) {
  const p = points.filter((p) => p[key] != null && Number.isFinite(p[key]));
  if (p.length < 2)
    return `<p class="empty">${esc(label)} needs at least two real observations.</p>`;
  const lo = Math.min(...p.map((x) => x[key])),
    hi = Math.max(...p.map((x) => x[key]));
  const span = hi - lo || Math.max(1, Math.abs(hi) * 0.01);
  const xy = p
    .map(
      (v, i) =>
        `${12 + (i / (p.length - 1)) * 876},${185 - ((v[key] - lo) / span) * 165}`,
    )
    .join(" ");
  return `<svg class="chart" viewBox="0 0 900 210" role="img" aria-label="${esc(label)}"><line x1="12" x2="888" y1="185" y2="185" stroke="#3b4c4d"/><polyline points="${xy}" fill="none" stroke="#b1ed86" stroke-width="2" vector-effect="non-scaling-stroke"/></svg><div class="chart-labels"><span>${esc(date(p[0].at))}</span><span>${format(lo)} – ${format(hi)}</span><span>${esc(date(p.at(-1).at))}</span></div>`;
}
function setupNotice() {
  return `<div class="notice"><h2>Start your copy portfolio</h2><p>Initialize simulated capital once, then select a trader and configure copying. This account is stored on the server.</p><a class="button primary" href="#/settings">Set up paper portfolio</a></div>`;
}
function positionTable(p) {
  return table(
    [
      "Market / outcome",
      "Source / action",
      "Shares",
      "Cost incl. fees",
      "Liquidation value",
      "Unrealized P&L",
      "Quote",
    ],
    p.map((x) => [
      `<strong>${esc(x.title)}</strong><br>${esc(x.outcome || "Outcome unavailable")}`,
      x.wallet.startsWith("alpha:") ? `${esc(x.wallet === "alpha:paper-lab" ? "Paper experiment" : "Alpha strategy")}${x.wallet === "alpha:paper-lab" ? `<br><a href="#/paper-close/${x.id}">Preview close →</a>` : ""}` : `<a href="#/trader/${esc(x.wallet)}">${short(x.wallet)}</a>`,
      num(x.shares, 4),
      money(x.cost),
      money(x.value),
      `<span class="${sign(x.unrealized_pnl)}">${money(x.unrealized_pnl)}</span>`,
      `${esc(date(x.verified_at || x.quote_at))}<br><small>${esc(x.mark_status)}</small>`,
    ]),
    "No open paper positions. Go to Find markets to review a paper trade.",
  );
}
function activityTable(items, compact = false) {
  return table(
    [
      "Time / source",
      "Trade",
      "Reference → fill",
      "Decision",
      "Execution",
    ],
    items.map((s) => [
      `${esc(date(s.detected_at))}<br>${s.wallet.startsWith("alpha:") ? esc(s.wallet === "alpha:paper-lab" ? "Paper experiment" : "Alpha strategy") : `<a href="#/trader/${esc(s.wallet)}">${short(s.wallet)}</a>`}`,
      `<strong>${esc(s.side)} ${esc(s.outcome || "Outcome unavailable")}</strong><br>${esc(s.title)}`,
      `${price(s.leader_price)} → ${price(s.fill?.price ?? s.decision.current_price)}<br><small>${s.wallet.startsWith("alpha:") ? "Observed quote reference" : `${num(s.decision.detection_latency_seconds, 2)}s detection delay`}</small>`,
      `${badge(s.state)}<br>${esc(s.reason)}${!compact ? `<details><summary>Decision audit</summary><pre>${esc(JSON.stringify({ decision: s.decision, transitions: s.transitions }, null, 2))}</pre></details>` : ""}${s.state === "DETECTED" && !s.decision.manual_approved ? `<button data-approve="${esc(s.id)}">Approve paper evaluation</button>` : ""}`,
      s.fill
        ? `${money(s.fill.notional)} · ${num(s.fill.shares, 4)} shares<br><small>${money(s.fill.fees)} fees${s.side === "SELL" ? ` · ${money(s.fill.realized_pnl)} realized P&L` : ""}</small>`
        : "—",
    ]),
    "No copy signals yet. Tracked leader trades will appear here, including skipped decisions.",
  );
}
async function dashboard() {
  const [p, a] = await Promise.all([
    request("/portfolio"),
    request("/activity?limit=6"),
  ]);
  return (
    title(
      "Copy portfolio",
      "Your copying, in focus.",
      "One account. Every copied trade explained. Quotes are observed; execution and capital are simulated.",
      `<a class="button primary" href="#/discover">Discover traders ↗</a>`,
    ) +
    (p.setup_required
      ? setupNotice()
      : metrics([
          ["Portfolio value", money(p.equity), p.valuation_status],
          ["Available cash", money(p.cash)],
          ["Capital in positions", money(p.capital_copying)],
          [
            "Today’s copy P&L",
            money(p.today_pnl),
            "Since UTC midnight",
            sign(p.today_pnl),
          ],
          [
            "Total copy P&L",
            money(p.total_pnl),
            "After paper execution fees",
            sign(p.total_pnl),
          ],
          [
            "30D return",
            pct(p.return_30d),
            "Requires 30 days of observed equity",
          ],
          ["Maximum drawdown", pct(p.max_drawdown), "Observed equity samples"],
          [
            "Traders copying",
            num(p.traders_copying),
            `${p.open_positions} open copied positions`,
          ],
        ]) +
        `<div class="grid-two"><section class="panel"><h2>Paper equity</h2>${chart(p.equity_curve, "equity", "Observed paper equity")}</section><section class="panel"><h2>Execution status</h2><p>${badge(p.reconciled ? "RECONCILED" : "RECONCILIATION FAILED")}</p><p>Allocated: ${money(p.allocated_capital)} · Unallocated: ${money(p.unallocated_capital)}</p><p>Pending decisions: ${p.pending_orders}</p><p class="muted">${esc(p.valuation_method)}</p><a href="#/settings">Feed health and risk settings →</a></section></div>`) +
    `<section class="panel"><h2>Recent copy executions</h2>${activityTable(a.items, true)}<a href="#/activity">View all activity →</a></section>`
  );
}
let discoverPage = 0,
  discoverQuery = "",
  discoverStatus = "",
  discoverSort = "quant";
async function discover() {
  const d = await request(
    `/discover?offset=${discoverPage * 40}&q=${encodeURIComponent(discoverQuery)}&status=${encodeURIComponent(discoverStatus)}&sort=${discoverSort}`,
  );
  return (
    title(
      "Trader research",
      "Discover traders.",
      "Ranked on realized evidence. Quant score measures historical evidence; it is not a probability of profit.",
    ) +
    `<form id="discover-filter" class="toolbar"><input name="q" aria-label="Search traders" placeholder="Search name or full wallet" value="${esc(discoverQuery)}"><select name="status" aria-label="Trader status">${["", "COPYABLE", "WATCH", "INSUFFICIENT DATA", "HIGH RISK", "LOW LIQUIDITY", "DATA SYNCING", "API ERROR"].map((x) => `<option ${x === discoverStatus ? "selected" : ""}>${x}</option>`).join("")}</select><select name="sort" aria-label="Sort traders">${[
      ["quant", "Quant score"],
      ["copyability", "Copyability"],
      ["markets", "Markets"],
    ]
      .map(
        ([v, n]) =>
          `<option value="${v}" ${v === discoverSort ? "selected" : ""}>${n}</option>`,
      )
      .join("")}</select><button>Apply</button></form>` +
    `<p class="muted">${d.total} traders · ${esc(d.source)} · Expected follower returns: ${esc(d.expected_return_status)}</p>` +
    table(
      [
        "Trader",
        "Quant / 100",
        "Copyability / 100",
        "Expected copy return",
        "Closed-position ROI",
        "Markets / active days",
        "Sample weight",
        "Capacity",
        "Status",
      ],
      d.items.map((t) => [
        `<a href="#/trader/${t.wallet}">${esc(t.name || short(t.wallet))} ↗</a><br><small>${esc(short(t.wallet))}</small>`,
        num(t.quant_score),
        num(t.copyability_score),
        pct(t.expected_copy_return),
        pct(t.trader_return),
        `${t.markets} / ${t.active_days}`,
        pct(t.sample_confidence),
        money(t.capacity),
        badge(t.status),
      ]),
      "No matching traders. History may be syncing; check Settings for progress and errors.",
    ) +
    `<div class="pagination"><button data-page="-1" ${discoverPage === 0 ? "disabled" : ""}>← Previous</button><span>${d.total ? d.offset + 1 : 0}–${Math.min(d.offset + d.items.length, d.total)} of ${d.total}</span><button data-page="1" ${d.offset + d.items.length >= d.total ? "disabled" : ""}>Next →</button></div><details class="panel"><summary>Add a public wallet for research</summary><form id="add-wallet" class="toolbar"><input name="wallet" aria-label="Wallet to research" required pattern="0x[0-9a-fA-F]{40}" placeholder="0x… full address"><button>Synchronize history</button></form></details>`
  );
}
async function trader(wallet) {
  const t = await request(`/traders/${wallet}`);
  return (
    title(
      "Trader evidence",
      t.name || short(t.wallet),
      "Historical results describe observed closed positions. Follower returns require actual delayed execution evidence.",
      `<a class="button primary" href="#/copy/${t.wallet}">Track / configure</a>`,
    ) +
    `<div class="toolbar"><span class="wallet">${esc(t.wallet)}</span><button data-copy-address="${t.wallet}">Copy address</button><button data-sync="${t.wallet}">Refresh history</button>${badge(t.status)}</div><p class="muted">History observed ${esc(date(t.history_at))}${t.history_bounded ? " · bounded recent history" : ""}</p>${t.history_error ? `<div class="error-box">${esc(t.history_error)}</div>` : ""}` +
    metrics([
      ["Quant score", num(t.quant_score), "Unvalidated evidence index"],
      [
        "Copyability score",
        num(t.copyability_score),
        `${t.copyability.attempts} measured paper attempts`,
      ],
      ["Expected copy return", pct(t.expected_copy_return), "Not validated"],
      [
        "Sample weight",
        pct(t.sample_confidence),
        "Evidence weight, not win probability",
      ],
      [
        "Eligible closed-position ROI",
        pct(t.trader_return),
        "Markets with at least $10 observed cost",
      ],
      [
        "Follower simulation ROI",
        pct(t.follower_simulation_return),
        "Missing historical execution coverage",
      ],
      ["Unique markets", num(t.markets)],
      ["Active days", num(t.active_days)],
    ]) +
    `<div class="grid-two"><section class="panel"><h2>Why this ranking</h2><h3>Evidence</h3><ul>${t.strengths.map((x) => `<li>${esc(x)}</li>`).join("") || "<li>Not enough evidence yet.</li>"}</ul><h3>Limitations</h3><ul>${t.weaknesses.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></section><section class="panel"><h2>Historical statistics</h2><div class="data-list">${[
      ["Completed positions", num(t.completed_positions)],
      ["Win rate", pct(t.win_rate)],
      ["Average winner", money(t.average_winner)],
      ["Average loser", money(t.average_loser)],
      ["Profit factor", num(t.profit_factor)],
      ["Risk-adjusted return", num(t.risk_adjusted_return)],
      ["Maximum drawdown", pct(t.max_drawdown)],
      ["Observed copy capacity", money(t.capacity)],
    ]
      .map(([k, v]) => `<p>${k}<strong>${v}</strong></p>`)
      .join("")}</div></section></div>` +
    `<section class="panel"><h2>Observed realized P&L</h2><p class="muted">Cumulative closed-position P&L; this is not the wallet’s equity curve. Deposits and open inventory are not reconstructed.</p>${chart(t.realized_pnl_curve, "realized_pnl", "Observed cumulative realized P&L")}</section>` +
    `<section class="panel"><h2>Follower comparison & alpha decay</h2><p>${badge(t.simulation.status)}</p><p>${esc(t.simulation.reason)}</p><p class="muted">${t.shadow_observations} post-detection quote observations collected. Delay samples are recorded at their actual timestamps; no invented 1-second history.</p></section>` +
    `<section class="panel"><h2>Market category breakdown</h2>${table(
      ["Category", "Markets", "Observed cost", "Realized P&L"],
      t.category_breakdown.map((c) => [
        esc(c.category),
        c.markets,
        money(c.cost),
        money(c.pnl),
      ]),
    )}</section>` +
    `<section class="panel"><h2>Recent leader trades</h2>${table(
      ["Time", "Market", "Action / outcome", "Price", "Shares", "Source"],
      t.recent_trades.map((x) => [
        esc(date(x.at)),
        esc(x.title),
        `${esc(x.side)} ${esc(x.outcome)}`,
        price(x.price),
        num(x.size),
        esc(x.source),
      ]),
    )}</section>` +
    `<section class="panel"><h2>Actual market price history</h2><p class="muted">Historical quotes for a recent traded outcome. This price chart is separate from trader or follower returns.</p>${t.recent_trades.find((x) => x.asset) ? `<button data-price-history="${esc(t.recent_trades.find((x) => x.asset).asset)}">Load market price history</button><div id="price-history"></div>` : '<p class="muted">No observed outcome token available yet.</p>'}</section><section class="panel"><h2>Historical closed positions</h2>${table(
      ["Observed close", "Market", "Outcome", "Cost", "Realized P&L", "ROI"],
      t.historical_positions
        .slice(0, 100)
        .map((x) => [
          esc(date(x.event_at)),
          esc(x.title),
          esc(x.outcome),
          money(x.cost),
          money(x.pnl),
          pct(x.roi),
        ]),
    )}<p class="muted">Showing up to 100 of ${t.historical_positions.length} observed closed positions.</p></section>` +
    `<section class="panel"><h2>Public open positions</h2>${table(
      ["Outcome token", "Outcome", "Shares", "Observed price", "Observed at"],
      t.public_positions
        .slice(0, 50)
        .map((p) => [
          `${esc(p.asset.slice(0, 16))}…`,
          esc(p.outcome),
          num(p.shares),
          price(p.observed_price),
          esc(date(p.observed_at)),
        ]),
    )}</section><details class="panel"><summary>Exact metric definitions and model inputs</summary><pre>${esc(JSON.stringify({ definitions: t.metric_definitions, evidence: t.evidence }, null, 2))}</pre></details>`
  );
}
async function copyTrader(wallet) {
  const [t, p] = await Promise.all([
    request(`/traders/${wallet}`),
    request("/portfolio"),
  ]);
  if (p.setup_required)
    return (
      title(
        "Copy trader",
        "Initialize your portfolio.",
        "Your trader selection will be available after setup.",
      ) + setupNotice()
    );
  const existing = p.traders.find((x) => x.wallet === wallet),
    q = existing?.policy || {};
  return (
    title(
      "Configure copying",
      `Copy ${t.name || short(wallet)}.`,
      "Allocation stays in the same portfolio. Every new trade passes fresh-price and risk checks.",
    ) +
    `<div class="notice">${badge("PAPER ONLY")} Expected net return is not validated. With the edge requirement enabled, entries will be skipped until a validated model exists. Observational paper research must be explicitly selected to collect execution results.</div><section class="panel"><p class="wallet">${esc(wallet)}</p><form id="copy-form" data-wallet="${wallet}"><div class="form-grid">
<label>Allocated capital ($)<input name="capital" type="number" min="1" max="${p.initial_cash}" step=".01" value="${existing?.capital || Math.min(500, p.unallocated_capital)}" required></label>
<label>Maximum position per trade ($)<input name="max_trade_usd" type="number" min="1" max="100000" value="${q.max_trade_usd || 25}" required></label>
<label>Maximum allocation per market (%)<input name="max_market_fraction" type="number" min=".1" max="100" step=".1" value="${(q.max_market_fraction ?? 0.05) * 100}" required></label>
<label>Minimum quant score (0–100)<input name="min_skill" type="number" min="0" max="100" value="${q.min_skill ?? 0}" required></label>
<label>Minimum copyability score (0–100)<input name="min_copyability" type="number" min="0" max="100" value="${q.min_copyability ?? 0}" required></label>
<label>Maximum execution slippage (%)<input name="max_slippage_fraction" type="number" min="0" max="20" step=".1" value="${(q.max_slippage_fraction ?? 0.02) * 100}" required></label>
<label>Maximum adverse move from leader (¢)<input name="max_price_deviation" type="number" min="0" max="20" step=".1" value="${(q.max_price_deviation ?? 0.02) * 100}" required></label>
<label>Daily loss bound (% of portfolio)<input name="max_daily_loss_fraction" type="number" min=".1" max="100" step=".1" value="${(q.max_daily_loss_fraction ?? 0.02) * 100}" required></label>
<label>Maximum copied trader drawdown (%)<input name="max_trader_drawdown_fraction" type="number" min=".1" max="100" step=".1" value="${(q.max_trader_drawdown_fraction ?? 0.1) * 100}" required></label>
<label>Maximum signal age (seconds)<input name="max_signal_age_seconds" type="number" min="1" max="3600" value="${q.max_signal_age_seconds || 60}" required></label>
<label class="check"><input name="copy_new_positions" type="checkbox" ${q.copy_new_positions === false ? "" : "checked"}>Copy new positions</label>
<label class="check"><input name="copy_exits" type="checkbox" ${q.copy_exits === false ? "" : "checked"}>Copy exits (an observed leader sale closes the copied lot, subject to liquidity)</label>
<label class="check"><input name="auto_execute" type="checkbox" ${q.auto_execute === false ? "" : "checked"}>Automatically evaluate and execute eligible paper trades</label>
<label class="check"><input name="research" type="checkbox" ${q.require_positive_edge === false ? "checked" : ""}>Allow observational paper trades without a validated expected-return estimate</label></div><p class="muted">Global portfolio limits also apply. Unknown categories share a conservative exposure bucket. Zero score thresholds permit paper observation, not a claim of trader quality.</p><button class="primary">${existing ? "Save copy configuration" : "Enable paper copying"}</button> <a class="button" href="#/trader/${wallet}">Back to trader</a><p class="inline-error" id="form-error" role="alert"></p></form></section>`
  );
}
async function myTraders() {
  const p = await request("/portfolio");
  if (p.setup_required) return setupNotice();
  return (
    title(
      "Your allocations",
      "My traders.",
      "See what each trader produces for your follower account. Pausing suspends copying; stopping blocks new entries and retains positions.",
    ) +
    table(
      [
        "Trader / status",
        "Allocation / exposure",
        "Today / total P&L",
        "Follower return",
        "Copied / skipped",
        "Average price slippage",
        "Controls",
      ],
      p.traders.map((t) => [
        `<a href="#/trader/${t.wallet}">${short(t.wallet)}</a><br>${badge(t.status)}`,
        `${money(t.capital)} / ${money(t.exposure)}<br>${t.positions} positions`,
        `${money(t.today_pnl)} / ${money(t.total_pnl)}`,
        pct(t.follower_return),
        `${t.copied} / ${t.skipped}`,
        `${price(t.average_slippage)}`,
        `<div class="actions">${t.status !== "STOPPED" ? `<button data-control="${t.status === "PAUSED" ? "resume" : "pause"}" data-wallet="${t.wallet}">${t.status === "PAUSED" ? "Resume" : "Pause"}</button>` : ""}<a class="button" href="#/copy/${t.wallet}">Edit</a>${t.status !== "STOPPED" ? `<button class="danger" data-control="stop" data-wallet="${t.wallet}">Stop copying</button>` : ""}<a class="button" href="#/trader/${t.wallet}">View trader</a></div>`,
      ]),
      "You are not copying any traders yet. Open Discover to choose one.",
    ) +
    `<div class="notice">Follower return is P&L divided by the current allocation. Comparable leader account returns and capture ratios are unavailable until matched capital histories exist.</div>`
  );
}
let activityPage = 0;
async function activity() {
  const a = await request(`/activity?offset=${activityPage * 50}`);
  return (
    title(
      "Decision journal",
      "Copy activity.",
      "Detected → current quote → risk decision → execution. Expand a decision to inspect its frozen inputs and state transitions.",
    ) +
    activityTable(a.items) +
    `<div class="pagination"><button data-activity-page="-1" ${activityPage === 0 ? "disabled" : ""}>← Previous</button><span>${a.total} decisions</span><button data-activity-page="1" ${(activityPage + 1) * 50 >= a.total ? "disabled" : ""}>Next →</button></div>`
  );
}
async function portfolio() {
  const p = await request("/portfolio");
  if (p.setup_required) return setupNotice();
  return (
    title(
      "Your paper account",
      "Portfolio.",
      "Your simulated cash, positions, fees and profit or loss.",
    ) +
    metrics([
      ["Cash", money(p.cash)],
      ["Equity", money(p.equity), p.valuation_status],
      ["Realized P&L", money(p.realized_pnl)],
      ["Unrealized P&L", money(p.unrealized_pnl)],
      ["Fees paid", money(p.fees)],
      ["Total return", pct(p.total_return)],
      ["Peak equity", money(p.peak_equity)],
      ["Maximum drawdown", pct(p.max_drawdown)],
    ]) +
    `<p>${badge(p.reconciled ? "RECONCILED" : "RECONCILIATION FAILED")} <span class="muted">Cash + open cost = starting capital + realized P&L. Difference: ${money(p.ledger_error)}.</span></p><section class="panel"><h2>Observed paper equity</h2>${chart(p.equity_curve, "equity", "Observed paper equity")}<p class="muted">${esc(p.valuation_method)}</p></section><section class="panel"><h2>Observed drawdown</h2>${chart(p.equity_curve, "drawdown", "Observed paper drawdown", pct)}</section><section class="panel"><h2>Observed paper execution</h2>${metrics(
      [
        ["Recorded fills", num(p.analytics.copied)],
        ["Trades skipped", num(p.analytics.skipped)],
        ["Signal fill rate", pct(p.analytics.signal_fill_rate)],
        [
          "Detection latency",
          p.analytics.mean_detection_seconds === null
            ? "—"
            : num(p.analytics.mean_detection_seconds) + " s",
        ],
        [
          "Detection → paper fill",
          p.analytics.mean_execution_seconds === null
            ? "—"
            : num(p.analytics.mean_execution_seconds) + " s",
        ],
        ["Profitable traders", num(p.analytics.profitable_traders)],
        ["Unprofitable traders", num(p.analytics.unprofitable_traders)],
        ["Exit-fill win rate", pct(p.analytics.realized_exit_fill_win_rate)],
      ],
    )}<p class="muted">${esc(p.analytics.note)}</p><details><summary>Execution cost attribution and metric availability</summary><pre>${esc(JSON.stringify(p.analytics, null, 2))}</pre></details></section><h2>Open paper positions</h2>${positionTable(p.positions)}`
  );
}
async function settingsPage() {
  const s = await request("/status");
  let p, error;
  try {
    p = await request("/portfolio");
  } catch (e) {
    error = e.message;
  }
  return (
    title(
      "Operations",
      "Settings & health.",
      "Manage your paper account and check live data connections. Wallet trading is not connected.",
    ) +
    `<div class="grid-two"><section class="panel"><h2>Paper account</h2>${error ? `<div class="error-box">${esc(error)}</div>` : p.setup_required ? `<form id="setup"><label>Initial simulated capital ($)<br><input name="capital" type="number" min="10" max="1000000" value="10000" required></label><p><button class="primary">Initialize paper portfolio</button></p><p class="inline-error" id="form-error"></p></form>` : `<p>${badge("PAPER")} ${money(p.cash)} cash · ${money(p.equity)} equity</p><p class="muted">Initialized once; browser refreshes never reset this balance.</p>`}<p>Manual paper trading ${s.manual_paper_enabled ? "enabled" : "disabled"} · automatic wallet copying ${s.copy_enabled ? "enabled" : "disabled"}</p><button id="global-resume" ${s.global_paused ? "" : "disabled"}>${s.global_paused ? "Release global pause" : "Paper execution enabled"}</button></section><section class="panel"><h2>Operator access</h2><p>Local paper access: ${s.local_paper_access ? "enabled for localhost" : "disabled"}. For remote access, set <code>POLYFLOW_OPERATOR_TOKEN</code> on the server.</p><form id="authorize"><label>Operator token<br><input name="token" type="password" autocomplete="off" required></label><p><button>Connect</button></p></form><p class="muted">Held in page memory only. Never saved in browser storage.</p></section></div>` +
    `${
      p && !p.setup_required
        ? `<section class="panel"><h2>Global portfolio risk limits</h2><form id="risk-form"><div class="form-grid">${[
            ["max_trade_usd", "Maximum trade ($)", 1],
            ["max_market_fraction", "Per market (%)", 100],
            ["max_category_fraction", "Per category (%)", 100],
            ["max_total_fraction", "Total exposure (%)", 100],
            ["max_daily_loss_fraction", "Daily marked loss (%)", 100],
            ["max_open_risk_fraction", "Capital at risk in open positions (%)", 100],
            ["max_drawdown_fraction", "Maximum drawdown (%)", 100],
            ["max_correlated_fraction", "Correlated trader group (%)", 100],
          ]
            .map(
              ([k, label, scale]) =>
                `<label>${label}<input name="${k}" type="number" min=".1" step=".1" max="${scale === 1 ? 100000 : 100}" value="${(p.policy[k] ?? 0.2) * scale}" required></label>`,
            )
            .join(
              "",
            )}</div><p><button>Save risk limits</button></p><p class="muted">These limits apply across traders. Existing positions are not automatically liquidated when a limit is lowered.</p></form></section>`
        : ""
    }<section class="panel"><h2>Data feeds</h2><p>${s.history_wallets_synced} wallets have synchronized history.</p>${table(
      [
        "Feed / source",
        "Status",
        "Last successful update",
        "Last attempt",
        "Details",
      ],
      Object.entries(s.feeds).map(([name, f]) => [
        `${esc(name)}<br><small>${esc(f.source || "—")}</small>`,
        badge(f.status),
        esc(date(f.last_success)),
        esc(date(f.last_attempt)),
        esc(f.error || f.latency_note || ""),
      ]),
    )}</section>` +
    `<section class="panel"><h2>Start paper experiments</h2><ol>${s.paper_setup.map((x) => `<li>${esc(x)}</li>`).join("")}</ol></section><section class="panel"><h2>Live execution</h2>${badge("NOT OPERATIONAL")}<ol>${s.live_setup.map((x) => `<li>${esc(x)}</li>`).join("")}</ol></section><details class="panel"><summary>System diagnostics</summary><pre>${esc(JSON.stringify(s, null, 2))}</pre></details>`
  );
}
function bind() {
  const on = (selector, event, fn) => $(selector)?.addEventListener(event, fn);
  const submit = (fn) => async (e) => {
    e.preventDefault();
    pageBusy = true;
    const button = e.target.querySelector("button");
    if (button) button.disabled = true;
    try {
      await fn(new FormData(e.target), e.target);
    } catch (error) {
      const target = $("#form-error");
      if (target) target.textContent = error.message;
      else toast(error.message);
    } finally {
      pageBusy = false;
      if (button?.isConnected) button.disabled = false;
    }
  };
  on(
    "#discover-filter",
    "submit",
    submit(async (f) => {
      discoverQuery = f.get("q");
      discoverStatus = f.get("status");
      discoverSort = f.get("sort");
      discoverPage = 0;
      await route();
    }),
  );
  on(
    "#add-wallet",
    "submit",
    submit(async (f) => {
      const r = await write("/track", { wallet: f.get("wallet") });
      location.hash = `/trader/${r.wallet}`;
    }),
  );
  on(
    "#risk-form",
    "submit",
    submit(async (f) => {
      const body = {};
      for (const [k, v] of f.entries())
        body[k] = Number(v) / (k === "max_trade_usd" ? 1 : 100);
      await write("/risk", body, "PUT");
      toast("Global risk limits saved");
      await route();
    }),
  );
  on(
    "#setup",
    "submit",
    submit(async (f) => {
      await write("/setup", { capital: Number(f.get("capital")) });
      toast("Paper portfolio initialized");
      await route();
    }),
  );
  on(
    "#authorize",
    "submit",
    submit(async (f, form) => {
      api.authorize(f.get("token"));
      form.reset();
      await request("/portfolio");
      toast("Connected");
      await route();
    }),
  );
  on("#global-resume", "click", async () => {
    try {
      await write("/control", { paused: false });
      toast("Global pause released");
      await refreshStatus();
    } catch (e) {
      toast(e.message);
    }
  });
  on(
    "#copy-form",
    "submit",
    submit(async (f, form) => {
      const policy = { paused: false };
      for (const k of [
        "max_trade_usd",
        "min_skill",
        "min_copyability",
        "max_signal_age_seconds",
      ])
        policy[k] = Number(f.get(k));
      for (const k of [
        "max_market_fraction",
        "max_slippage_fraction",
        "max_price_deviation",
        "max_daily_loss_fraction",
        "max_trader_drawdown_fraction",
      ])
        policy[k] = Number(f.get(k)) / 100;
      for (const k of ["copy_new_positions", "copy_exits", "auto_execute"])
        policy[k] = f.has(k);
      policy.require_positive_edge = !f.has("research");
      await write(
        `/allocations/${form.dataset.wallet}`,
        { capital: Number(f.get("capital")), policy },
        "PUT",
      );
      toast("Copy configuration saved");
      location.hash = "/my-traders";
    }),
  );
  document.querySelectorAll("[data-page]").forEach(
    (b) =>
      (b.onclick = () => {
        discoverPage += Number(b.dataset.page);
        route();
      }),
  );
  document.querySelectorAll("[data-activity-page]").forEach(
    (b) =>
      (b.onclick = () => {
        activityPage += Number(b.dataset.activityPage);
        route();
      }),
  );
  document.querySelectorAll("[data-copy-address]").forEach(
    (b) =>
      (b.onclick = async () => {
        try {
          await navigator.clipboard.writeText(b.dataset.copyAddress);
          toast("Wallet address copied");
        } catch {
          toast("Clipboard unavailable; select the full address above.");
        }
      }),
  );
  document.querySelectorAll("[data-sync]").forEach(
    (b) =>
      (b.onclick = async () => {
        try {
          await write(`/traders/${b.dataset.sync}/sync`, {});
          toast("History synchronization started");
        } catch (e) {
          toast(e.message);
        }
      }),
  );
  document.querySelectorAll("[data-control]").forEach(
    (b) =>
      (b.onclick = async () => {
        try {
          await write(`/allocations/${b.dataset.wallet}/control`, {
            action: b.dataset.control,
          });
          await route();
        } catch (e) {
          toast(e.message);
        }
      }),
  );
  document.querySelectorAll("[data-price-history]").forEach(
    (b) =>
      (b.onclick = async () => {
        const box = $("#price-history");
        box.innerHTML =
          '<p class="empty">Loading observed historical prices…</p>';
        try {
          const data = await request(`/prices/${b.dataset.priceHistory}`);
          box.innerHTML =
            chart(
              data.history.map((x) => ({
                at: new Date(x.t * 1000).toISOString(),
                price: x.p,
              })),
              "price",
              "Observed market prices",
              price,
            ) +
            `<p class="muted">${esc(data.source)} · ${esc(data.resolution)}</p>`;
        } catch (e) {
          box.innerHTML = `<div class="error-box">${esc(e.message)}</div>`;
        }
      }),
  );
  document.querySelectorAll("[data-approve]").forEach(
    (b) =>
      (b.onclick = async () => {
        try {
          await write(`/activity/${b.dataset.approve}/approve`, {});
          toast("Queued for fresh quote and risk evaluation");
          await route();
        } catch (e) {
          toast(e.message);
        }
      }),
  );
}
async function route(background = false) {
  const mine = ++generation;
  const parts = location.hash.replace(/^#\/?/, "").split("/");
  const key = parts[0] || "";
  const routes = {
    "": marketsPage,
    markets: marketsPage,
    nba: nbaPage,
    overview: alphaDashboard,
    opportunities: opportunitiesPage,
    traders: alphaTraders,
    research: researchPage,
    paper: paperPage,
    "paper-close": paperClosePage,
    discover,
    "my-traders": myTraders,
    activity: alphaActivity,
    portfolio,
    settings: settingsPage,
  };
  document
    .querySelectorAll("nav a")
    .forEach((a) =>
      a.classList.toggle("active", a.getAttribute("href") === "#/" + key),
    );
  if (!background)
    $("#app").innerHTML = '<p class="empty" role="status">Loading…</p>';
  try {
    const html =
      key === "trader"
        ? await alphaTrader(parts[1])
        : key === "copy"
          ? await alphaCopy(parts[1])
          : await (routes[key] || dashboard)();
    if (mine !== generation) return;
    $("#app").innerHTML = html;
    bind();
    bindAlpha();
  } catch (error) {
    if (mine !== generation) return;
    $("#app").innerHTML =
      `<div class="error-box"><h2>Unable to load this page</h2><p>${esc(error.message)}</p><button id="retry">Retry</button> <a href="#/settings">Open settings</a></div>`;
    $("#retry").onclick = () => route();
  }
}
async function refreshStatus() {
  try {
    latestStatus = await request("/status");
    const t = latestStatus.feeds.alpha_market;
    const q = latestStatus.feeds.alpha_rest;
    $("#system-strip").innerHTML =
      `${badge(latestStatus.global_paused ? "PAPER TRADING PAUSED" : "PAPER MODE")}<span>Market stream: ${esc(t.status)}</span><span>Quote verification: ${esc(q.status)}</span><span>${location.hash.startsWith("#/nba") ? "NBA comparisons refresh every 30s" : "Quotes refresh every 5s"}</span><a href="#/settings">Connection details</a>`;
  } catch (e) {
    $("#system-strip").innerHTML =
      `${badge("API ERROR")} ${esc(e.message)} <a href="#/settings">Troubleshoot</a>`;
  }
}
$("#emergency").onclick = async () => {
  try {
    await write("/control", { paused: true });
    toast("All copying paused; pending decisions cancelled");
    await refreshStatus();
    await route();
  } catch (e) {
    toast(e.message);
  }
};
addEventListener("hashchange", () => {
  window.scrollTo(0, 0);
  route();
});
setInterval(() => {
  refreshStatus();
  expireNbaQuotes();
  const key = location.hash.replace(/^#\/?/, "");
  if (
    !pageBusy &&
    ["", "markets", "nba", "overview", "activity", "portfolio", "my-traders", "opportunities"].includes(key) &&
    !document.activeElement?.matches('input,select,textarea') &&
    !document.querySelector("details[open]")
  )
    route(true);
}, 5000);
refreshStatus();
route();
