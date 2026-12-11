"""Import a discovered official NBA PDF; never guess unlisted report URLs."""

import argparse
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path

import httpx

from app.nba.official import parse
from research.overnight import atomic


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    if not re.fullmatch(
        r"https://ak-static.cms.nba.com/referee/injury/Injury-Report_[0-9_-]+[AP]M\.pdf", a.url
    ):
        raise ValueError("Use an official discovered NBA report URL")
    r = httpx.get(a.url, timeout=20)
    r.raise_for_status()
    data = parse(r.content)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    fingerprint = hashlib.sha256(r.content).hexdigest()
    (a.out.parent / (fingerprint + ".pdf")).write_bytes(r.content)
    data.update(
        url=a.url,
        sha256=fingerprint,
        received_at=datetime.now(UTC).isoformat(),
        refresh_status="MANUAL SNAPSHOT; automatic NBA website access returned HTTP 403",
    )
    atomic(a.out, data)
    print(
        json.dumps(
            dict(
                teams=len(data["teams"]),
                players=sum(len(t["players"]) for t in data["teams"].values()),
                published_at=data["published_at"],
            )
        )
    )


if __name__ == "__main__":
    main()
