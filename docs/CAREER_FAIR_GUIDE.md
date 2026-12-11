# PolyFlow career-fair demo — September 9, 2026

PolyFlow is a research and paper-execution system using real public Polymarket data. The local application runs at http://127.0.0.1:8000/dashboard. No credentials are needed for this laptop demo. Live-money execution remains unavailable.

## A two-minute walkthrough

1. **Research:** Show the trained sports model, the chronological evaluation and its no-move baseline. Explain that the model is experimental and automatic promotion is blocked.
2. **Activity:** Show the three new paper fills, including the Patriots round trip and its actual after-cost loss. Expand a decision audit or order transition record.
3. **Portfolio:** Show the reconciled server account, the preserved Liverpool position and the new Arsenal experiment. The Arsenal row has **Preview close**.
4. **Opportunities → Open sports paper lab:** Choose a market and a small budget. **Preview fresh paper quote** shows outcome, shares, executable estimate, fees, hard price limit and expiry. Submit within 60 seconds. The backend refreshes the quote and rechecks risk; it may reject or partially fill.
5. **Settings:** Show the separate open-capital, daily-loss and drawdown limits, plus real feed health. **Pause all** blocks new paper executions. Resume from Settings when ready to trade again.

Opening a preview does not move money. A paper fill changes the same cash, fill and position ledger used by the preserved copying system. Refreshing the browser never resets it.

## What was actually demonstrated

All three executions happened before the requested 7:45 a.m. Chicago deadline:

| Chicago time | Paper action | Market | Shares | Fill price | Fees |
|---|---|---|---:|---:|---:|
| 1:52:46 a.m. | Buy Patriots | Patriots vs. Seahawks | 24.857734 | 39.039¢ | $0.295789 |
| 1:53:26 a.m. | Sell Patriots | Patriots vs. Seahawks | 24.857734 | 37.962¢ | $0.292711 |
| 1:54:22 a.m. | Buy Yes | Arsenal FC to win September 9 | 16.324024 | 60.06¢ | $0.195790 |

Each entry spent approximately $10 including fees. The Patriots round trip realized **−$0.856218**, including entry/exit costs. The Arsenal experiment was left open. These were user-directed paper experiments, not validated model recommendations. The original Liverpool position was preserved.

At the 2:01 a.m. Chicago snapshot: cash **$9,864.14**, equity **$9,989.08**, two open positions, realized P&L **−$0.86**, reconciliation passed. Equity and positions can change after this snapshot as new quotes and configured exits arrive.

## The model, accurately described

A fixed ridge-regression pilot was trained on **433 recorded observations across seven sports markets**. One observation was purged at a split boundary: 259 training observations, 86 validation observations and 87 test observations. The target is **five-second midpoint price movement**, not a sports winner or a probability of trading profit.

| Split | Model RMSE | No-price-change RMSE |
|---|---:|---:|
| Train | 0.3633¢ | 0.3673¢ |
| Validation | 0.6862¢ | 0.6766¢ |
| Test | 0.5054¢ | 0.4985¢ |

Lower RMSE is better. The model performed slightly worse than the simple baseline on the later test window. That is a result, not a reason to tune against the test period or conceal it. The artifact remains **RESEARCH PILOT**, with automatic model execution disabled.

The test contains only two markets; markets can repeat across splits. This limited study does not establish unseen-market generalization or profitable after-cost execution. The ten feature slots include price/spread, imbalance, momentum, volatility, depth, volume, flow ratio, consensus and time remaining. Consensus was unavailable in this dataset and was imputed from the training data.

Model ID: `3f51bee353a481b58ecac3aca2f7596b9a0d61b58bbb90f7d205e0be6383a400`.

The first run came from the local working tree based on commit `5f5b956`; its trainer was not yet committed. The final trainer reproduced its frozen dataset metrics and coefficients exactly. The frozen dataset SHA-256 is `16c53ff35ce5c7e5d176322a366adcaa4cc61bcf6d04f526d611a94da42e0ce4`.

## Why evaluations still say skip

The app now separates the underlying evaluation from the execution pause:

- **Model not validated:** no validated after-cost directional forecast applies. The research pilot is shown separately.
- **No net edge:** the examined trade loses its gross advantage after fees, execution costs and buffers.
- **Refreshing quote:** current verified book evidence is missing or invalid.
- **Contract check needed:** official complementary-token or fee evidence is unavailable.

A row is a market evaluation, not a recommendation. Paper lab is the explicit experiment workflow. A Copy configuration tracks wallet evidence and retains legacy exits; it does not override the alpha router's entry checks.

## Fixes in this delivery

- Preserved known market categories when Gamma returns missing category fields.
- Added discovery from officially tagged sports events; a real refresh retrieved 300 sports markets. The default live recorder is bounded to 20 selected sports markets, with owned markets prioritized. It can return fewer executable books.
- Added periodic official REST book verification while preserving the original exchange timestamp. An unchanged old book timestamp is distinct from a fresh HTTP confirmation. Raw stream/replay observations keep their stricter source-time checks.
- Separated daily marked P&L limits from open-capital exposure. Old policy caps are retained on load rather than silently increased.
- Removed the unnecessary blanket exclusion of negative-risk **same-condition binary pairs**. Official token identity, active status, fees, depth and the two-leg payoff are still required. Cross-condition conversion is not implemented.
- Added single-use paper previews, hard price collars, refreshed submissions, duplicate protection, partial-fill remainder cancellation and manual closes in the existing ledger.
- Added model results, baseline comparisons, actual held-out observations and model limitations to Research.
- Put recorded fills and realized P&L first in Activity. Fixed links that incorrectly treated an alpha strategy as a public trader wallet.
- Added clearer skip explanations, current-opportunity refresh, quote provenance and health reporting. Partial wallet syncs retain successful data and report partial coverage rather than presenting the entire batch as failed.

The official interfaces used for category discovery are [tag lookup](https://docs.polymarket.com/api-reference/tags/get-tag-by-slug) and [tag-filtered event discovery](https://docs.polymarket.com/api-reference/events/list-events). The distinction between binary complete sets and negative-risk conversion follows [position mechanics](https://docs.polymarket.com/trading/positions/how-positions-work) and [negative-risk documentation](https://docs.polymarket.com/concepts/negative-risk).

## Verification and limits

- **152 backend tests passed; one optional PostgreSQL integration test skipped.**
- **Three frontend API tests passed.** Ruff and JavaScript syntax checks passed.
- Chrome checks covered Dashboard, Research, Opportunities, the paper preview/buy/close flow, Portfolio, Activity, Settings, trader discovery/detail and the preserved configuration page.
- No live orders, wallets, funds or credentials were used. The local ledger reconciled after the browser executions.

The platform is a functioning paper research demo, not a completed profitable trading system. Maker-fill/adverse-selection coverage is still sparse and often unknown; fair-value models and external sports information are not validated. Some historical wallet-market categories remain unclassified. Public API errors and stream reconnects can still occur; missing evidence is reported rather than filled in.

The next defensible research step is to collect independent forward observations over more markets and days, compare against frozen baselines after realistic entry/exit costs, and promote a model only if that evidence supports it. More training iterations on the same short test window would not establish an edge.

## Run and fallback

From the repository, run `bash run.sh`. It uses the existing `polyflow_live.db` and simulated capital with real public data. The delivered **Open PolyFlow.command** opens the running app or starts it in Terminal. Keep that Terminal and the laptop running during the demonstration.

The delivered **CAREER_FAIR_DEMO.html** is a self-contained recorded snapshot. Double-click it if internet or the backend is unavailable. It explicitly identifies its capture time and performs no trading. Do not describe its prices as current. `bash run.sh offline` instead uses synthetic fixtures in a separate database; that is a development mode, not this recorded demo.

No additional input is needed for the local demo. GitHub publication remains blocked by the previously observed repository-write/authentication failure. This delivery includes local commits, a source archive and a patch; it does not claim the remote repository was updated.
