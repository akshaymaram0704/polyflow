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
