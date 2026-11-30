"""Run the assessor over labeled cases and record predictions for calibration.

Cases file (YAML or JSONL), one case per area assessment:

    - id: wfp24003810-roof
      area_id: roof
      level: essential
      photos: ["example_data/WFP24003810/Roof Cover Material Photos/01 Roof Cover Material Photos.jpg"]
      context: null
      expected:            # ground-truth status per item (items omitted are not scored)
        roof_class_a: compliant
        roof_debris: compliant

Output: JSONL, one line per scored item: case, area, item, expected, predicted, confidence, decision.

    uv run python eval/run_eval.py eval/cases.example.yaml --out eval/results/run.jsonl
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

import yaml

from wfph_mcp.assess import Assessor
from wfph_mcp.config import Settings
from wfph_mcp.providers import build_provider
from wfph_mcp.rules import load_catalog


def load_cases(path: Path) -> list[dict]:
    text = path.read_text()
    if path.suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    return yaml.safe_load(text)


async def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cases", type=Path)
    p.add_argument("--out", type=Path, default=Path("eval/results/run.jsonl"))
    p.add_argument("--repeat", type=int, default=1, help="repeat each case to measure stability")
    args = p.parse_args()

    settings = Settings()
    catalog = load_catalog()
    assessor = Assessor(settings, catalog, build_provider(settings))
    cases = load_cases(args.cases)
    args.out.parent.mkdir(parents=True, exist_ok=True)

    async def run_case(case: dict, rep: int) -> list[dict]:
        a = await assessor.assess_area(
            case["area_id"],
            [str(Path(p).resolve()) if not p.startswith("http") else p for p in case["photos"]],
            level=case.get("level", "essential"),
            context=case.get("context"),
            item_ids=list(case.get("expected") or {}) or None,
        )
        rows = []
        for item in a.items:
            rows.append(
                {
                    "case": case["id"],
                    "repeat": rep,
                    "area_id": a.area_id,
                    "item_id": item.item_id,
                    "expected": (case.get("expected") or {}).get(item.item_id),
                    "predicted": item.status,
                    "confidence": item.confidence,
                    "decision": item.decision,
                    "tokens": a.usage.total_tokens,
                    "latency_ms": a.latency_ms,
                }
            )
        return rows

    results = await asyncio.gather(*(run_case(c, r) for c in cases for r in range(args.repeat)))
    rows = [row for batch in results for row in batch]
    with args.out.open("w") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")
    scored = [r for r in rows if r["expected"]]
    correct = sum(r["expected"] == r["predicted"] for r in scored)
    print(
        f"{len(rows)} items, {len(scored)} scored, accuracy {correct / max(1, len(scored)):.2%} -> {args.out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
