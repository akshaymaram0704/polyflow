# Reproducible research

Install optional research dependencies with `pip install -e '.[dev,research]'`.
Production requests do not import scikit-learn or train models.

```bash
python -m research.collect --output research/data/my-capture --wallets 30 --pages 6
python -m research.evaluate --capture research/data/my-capture --output research/results/my-run
pytest tests/test_research.py tests/test_skill.py
```

Collection refuses to overwrite an existing capture. The manifest records request
parameters, response status, collection timestamps and SHA-256 hashes. Capture
selection uses current activity and is not a historical investable universe.
Every observation's `known_at` is its actual collection time. Do not replace that
with the closed-position API's timestamp to force backtests to run.

The 2026-09-08 capture produced 8,247 closed-position rows and **zero** usable past
snapshots under strict availability rules. Current descriptive scores/correlations
are not evidence of prediction. See `results/20260908/evaluation.json` and
`../docs/QUANT_AND_COPY_REPORT.md` for limitations and exact definitions.

`evaluate.compare` provides baseline/linear/regularized/logistic/tree experiments
when sufficient labeled, purged chronological cohorts exist. It emits coefficients
and preprocessing values if an experiment succeeds; no live model is automatically
promoted. `replay.replay` operates on recorded books, fee schedules, frozen ranking
runs and explicit resolution proofs. It is a research simulator, not a production
order gateway, and cannot replace missing historical execution conditions.

## Fresh sports price training

This experiment is separate from 90-day trader ranking. It learns five-second
midpoint changes from newly recorded public sports books. A fixed protocol is in
`docs/PRICE_PILOT_PROTOCOL.md`; no model is enabled for trading.

```sh
python -m research.record_sports --state research/data/sports-session --minutes 20 --markets 20
python -m research.price_training --database research/data/sports-session/tape.db --out research/results/overnight-price-session
```

The recorder uses an isolated database, refuses to overwrite a session, prefers
near-term officially tagged sports markets, and disables all order execution.
It writes a status file every 30 seconds and stops at its duration or 512 MiB
storage guard. Treat that status as a progress snapshot; the database is the
source of exact final row counts. Feed gaps remain missing labels.

Training compares Ridge alpha 1/10/100 on a chronological validation interval,
with train-only preprocessing and a purge at each split boundary. The chosen
configuration, dataset, trainer and protocol hashes are frozen before the newest
test period. Repeating the command reuses frozen results; changed data or trainer
requires a new output directory. Test results compare the frozen candidate with
current alpha 10, no-change and training-mean forecasts. Artifacts remain disabled
research pilots even if price error improves. Related contracts, short coverage,
and missing execution economics prevent profitability claims.
