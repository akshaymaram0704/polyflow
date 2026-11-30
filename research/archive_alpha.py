"""Export a complete frozen alpha capture to gzip with a content manifest; never purge.

python -m research.archive_alpha --database polyflow_live.db --output capture.jsonl.gz
Long-running deployments should archive/partition raw tape before increasing coverage.
"""

import argparse
import gzip
import hashlib
import json
import sqlite3
from pathlib import Path

TABLES = (
    "alpha_tape",
    "alpha_samples",
    "alpha_definitions",
    "alpha_anchors",
    "alpha_markouts",
    "alpha_specialization",
    "alpha_decisions",
    "alpha_models",
    "alpha_paper_orders",
    "alpha_orders",
)


def archive(database, output):
    destination = Path(output)
    if destination.exists():
        raise FileExistsError("capture already exists; choose a new immutable filename")
    destination.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(f"file:{Path(database).resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("BEGIN")
    counts = {}
    sha = hashlib.sha256()
    with gzip.open(destination, "wb") as handle:
        for table in TABLES:
            counts[table] = 0
            for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid"):
                line = (
                    json.dumps({"table": table, "row": dict(row)}, sort_keys=True) + "\n"
                ).encode()
                handle.write(line)
                sha.update(line)
                counts[table] += 1
    connection.close()
    manifest = {
        "counts": counts,
        "uncompressed_sha256": sha.hexdigest(),
        "bytes": destination.stat().st_size,
        "format": "one table-tagged SQLite row per JSON line",
        "consistent_snapshot": True,
    }
    destination.with_suffix(destination.suffix + ".manifest.json").write_text(
        json.dumps(manifest, indent=2)
    )
    return manifest


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--database", required=True)
    p.add_argument("--output", required=True)
    a = p.parse_args()
    print(json.dumps(archive(a.database, a.output), indent=2))
