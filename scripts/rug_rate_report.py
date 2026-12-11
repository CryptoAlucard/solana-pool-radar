"""Recompute the rug-rate-by-bucket numbers from a radar database.

Usage:
    python scripts/rug_rate_report.py [path/to/radar.db] [--first-seen-before ISO] [--max-lag 600]

Reads the database read-only and prints, for pools in the new-pools feed with a
finalized score and a terminal 24h check taken within --max-lag seconds of the
checkpoint, the share rugged per risk bucket under:

- the current score (pool type + thin curve reserve), and
- the old rubric, recomputed by adding up the stored points of the old checks
  (liquidity, traders, GT score, mint, freeze, honeypot, holders, concentration),
  which are still saved on every pool as context.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

NEW_COMPONENTS = ("pool_type", "thin_curve_reserve")


def band(score: int) -> str:
    if score < 40:
        return "lower"
    if score < 70:
        return "elevated"
    return "high"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("db", nargs="?", default=str(Path(__file__).resolve().parent.parent / "data" / "radar.db"))
    parser.add_argument("--max-lag", type=int, default=600, help="max seconds between the 24h mark and the check")
    parser.add_argument("--first-seen-before", default=None, help="only pools first seen before this ISO time")
    args = parser.parse_args()

    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    rows = conn.execute(
        """
        SELECT p.risk_score, p.reasons_json, k.status, p.first_seen_at, k.checked_at
        FROM pools p JOIN checks k ON k.pool_address = p.pool_address
        WHERE p.source = 'new_pools' AND p.score_finalized = 1 AND k.checkpoint = '24h'
          AND k.status IN ('alive', 'dead', 'rugged')
          AND k.lag_seconds IS NOT NULL AND k.lag_seconds <= ?
        """,
        (args.max_lag,),
    ).fetchall()
    if args.first_seen_before:
        rows = [r for r in rows if r[3] < args.first_seen_before]
    if not rows:
        print("no completed 24h checks yet")
        return 1

    new = defaultdict(lambda: [0, 0])
    old = defaultdict(lambda: [0, 0])
    for score, reasons_json, status, _first_seen, _checked in rows:
        reasons = json.loads(reasons_json)
        old_score = min(100, sum(r["points"] for r in reasons if r["code"] not in NEW_COMPONENTS))
        for table, key in ((new, band(int(score))), (old, band(old_score))):
            table[key][0] += 1
            table[key][1] += status == "rugged"

    print(f"pools: {len(rows)}")
    print(f"first seen: {min(r[3] for r in rows)} .. {max(r[3] for r in rows)} (UTC)")
    print(f"{'bucket':<10}{'old rubric':>26}{'current score':>26}")
    for name in ("lower", "elevated", "high"):
        cells = []
        for table in (old, new):
            total, rugged = table[name]
            cells.append(f"{rugged}/{total} = {100 * rugged / total:.1f}%" if total else "-")
        print(f"{name:<10}{cells[0]:>26}{cells[1]:>26}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
