"""Compatibility CLI for the current public Data API v2 collector.

Raw responses are checksummed gzip files; observations retain collection-time
known_at. The former v1 endpoints were retired on 2026-11-02. This collector
captures bounded closed histories and the discovery trade tape, not order books.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from research.overnight import Run, atomic, capture


async def collect(output: Path, wallets: int = 30, pages: int = 6):
    output.mkdir(parents=True, exist_ok=False)
    rows = await asyncio.to_thread(capture, output, wallets, pages)
    # Retain the original evaluator's observations.jsonl input contract.
    (output / "observations.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    manifest = json.loads((output / "capture-manifest.json").read_text())
    atomic(output / "manifest.json", manifest)
    run = Run(output)
    run.checkpoint("research-capture-complete")
    run.stop.set()
    print(json.dumps({k: v for k, v in manifest.items() if k != "requests"}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--wallets", type=int, default=30, choices=range(4, 101))
    parser.add_argument("--pages", type=int, default=6, choices=range(1, 11))
    args = parser.parse_args()
    asyncio.run(collect(args.output, args.wallets, args.pages))
