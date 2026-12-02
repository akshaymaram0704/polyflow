# Sports price pilot protocol — December 1, 2026

Separate from the unchanged 90-day trader-ranking protocol. Record a new,
fixed universe of 20 official sports markets for 20 minutes; prefer near-term
markets, then liquidity. No orders. Preserve source, receipt and persistence
times, raw tape, connection IDs and snapshots. Refuse source latency over two
seconds when constructing training examples; target five-second midpoint change
with a label no more than one second late, within the same connection.

One example per market per nonoverlapping horizon. Chronological 60/20/20 split;
purge labels crossing subsequent feature-time boundaries, including equal times.
Train-only imputation and scaling. Compare Ridge alpha 1, 10 and 100 on validation
RMSE. Current alpha 10, no-change and training-mean forecasts are baselines.
Freeze the dataset identity, split dates, alpha and validation metrics before
opening the newest test results. Test only the frozen winner and those baselines.
Never select or tune on test. At least 120 examples, three markets and 20 rows
per split are required. Report coverage, split market overlap, RMSE/MAE,
nonzero-move coverage, per-market errors and inference time. Resample by market
for uncertainty only when there are at least ten independent market IDs; related
contracts and shared time shocks still limit interpretation.

A numerical test RMSE improvement is descriptive. Twenty minutes of related
sports contracts cannot validate profitability, follower fills, net edge or
out-of-day performance. All saved artifacts remain RESEARCH PILOT, enabled=false.
No automatic replacement of production rankings or trade recommendations.
