"""Calibrate auto-accept thresholds from run_eval.py output.

For each candidate threshold, reports precision (accuracy of auto-accepted items) and coverage
(share auto-accepted), separately for predicted-compliant and other statuses, and recommends the lowest
threshold reaching the target precision. Also prints a reliability table (confidence bin vs accuracy).

    uv run python eval/calibrate.py eval/results/run.jsonl --target-compliant 0.97 --target-other 0.90
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path


def sweep(rows: list[dict], target: float) -> tuple[float | None, list[tuple[float, float, float, int]]]:
    table = []
    best = None
    for t in [x / 100 for x in range(50, 100, 5)]:
        acc = [r for r in rows if r["confidence"] >= t]
        if not acc:
            table.append((t, float("nan"), 0.0, 0))
            continue
        prec = sum(r["expected"] == r["predicted"] for r in acc) / len(acc)
        table.append((t, prec, len(acc) / len(rows), len(acc)))
        if best is None and prec >= target:
            best = t
    return best, table


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("results", type=Path)
    p.add_argument("--target-compliant", type=float, default=0.97)
    p.add_argument("--target-other", type=float, default=0.90)
    args = p.parse_args()

    rows = [json.loads(line) for line in args.results.read_text().splitlines() if line.strip()]
    rows = [r for r in rows if r.get("expected")]
    if not rows:
        raise SystemExit("no labeled rows")

    print("Confusion (expected -> predicted):")
    for (e, pr), n in sorted(Counter((r["expected"], r["predicted"]) for r in rows).items()):
        print(f"  {e:<16} -> {pr:<16} {n}")

    print("\nReliability (confidence bin: n, accuracy):")
    bins: dict[float, list[bool]] = {}
    for r in rows:
        b = min(0.9, int(r["confidence"] * 10) / 10)
        bins.setdefault(b, []).append(r["expected"] == r["predicted"])
    for b in sorted(bins):
        v = bins[b]
        print(f"  [{b:.1f}, {b + 0.1:.1f}): n={len(v):<4} acc={sum(v) / len(v):.2%}")

    for name, subset, target in [
        ("compliant", [r for r in rows if r["predicted"] == "compliant"], args.target_compliant),
        ("other", [r for r in rows if r["predicted"] != "compliant"], args.target_other),
    ]:
        if not subset:
            continue
        best, table = sweep(subset, target)
        print(f"\nPredicted {name} (n={len(subset)}), target precision {target:.0%}:")
        for t, prec, cov, n in table:
            print(f"  t={t:.2f} precision={prec:.2%} coverage={cov:.2%} n={n}")
        env = "WFPH_COMPLIANT_THRESHOLD" if name == "compliant" else "WFPH_CONFIDENCE_THRESHOLD"
        print(f"  -> recommended {env}={best if best is not None else 'none (keep human review)'}")


if __name__ == "__main__":
    main()
