"""Real end-to-end smoke test against the OpenAI API using the example IBHS photo folders.

Runs a few areas through the actual MCP tools via an in-process MCP client, with local-file access
enabled and small images to keep cost low. Requires OPENAI_API_KEY in the environment (never printed).

    uv run python scripts/smoke_test.py
    uv run python scripts/smoke_test.py --areas roof vents --photos 3 --json out.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[1] / "example_data" / "WFP24003810"
# Area -> photo categories to draw from (smoke-test selection).
AREA_CATEGORIES = {
    "zone_0_5": ["0-5 Feet Photos"],
    "wall_base_6in": ["Six Inch Vertical Photos"],
    "roof": ["Roof Cover Material Photos"],
    "vents": ["Home Exterior Vent Photos", "Roof Vent Photos"],
    "zone_5_30": ["5-30 Feet Photos"],
    "gutters": ["Gutter and Downspout Photos"],
    "decks": ["Decks Photos"],
}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    p.add_argument("--areas", nargs="+", default=["zone_0_5", "wall_base_6in", "roof", "vents"])
    p.add_argument("--photos", type=int, default=4, help="photos per area (sampled evenly)")
    p.add_argument("--level", choices=["essential", "enhanced"], default="essential")
    p.add_argument("--max-edge", type=int, default=1024)
    p.add_argument("--detail", choices=["low", "high", "auto"], default="high")
    p.add_argument("--model", default=None, help="override WFPH_OPENAI_MODEL")
    p.add_argument("--json", type=Path, default=None, help="write full results to this file")
    return p.parse_args()


async def main() -> int:
    args = parse_args()
    if not os.environ.get("OPENAI_API_KEY"):
        print("OPENAI_API_KEY is not set", file=sys.stderr)
        return 2
    root = args.root.resolve()
    if not root.is_dir():
        print(f"example data not found: {root}", file=sys.stderr)
        return 2

    # Configure before importing settings (env is read at construction).
    os.environ.update(
        {
            "WFPH_ALLOW_LOCAL_FILES": "true",
            "WFPH_LOCAL_FILES_ROOT": str(root),
            "WFPH_IMAGE_MAX_EDGE": str(args.max_edge),
            "WFPH_IMAGE_DETAIL": args.detail,
        }
    )
    if args.model:
        os.environ["WFPH_OPENAI_MODEL"] = args.model

    import logging

    from mcp import Client

    from wfph_mcp.config import Settings
    from wfph_mcp.ibhs import collect_category_photos, sample_evenly
    from wfph_mcp.server import create_server

    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings()
    by_cat = collect_category_photos(root)
    requests = []
    for area in args.areas:
        files = [f for c in AREA_CATEGORIES.get(area, []) for f in by_cat.get(c, [])]
        if not files:
            print(f"skip {area}: no photos", file=sys.stderr)
            continue
        requests.append({"area_id": area, "photo_urls": [str(f) for f in sample_evenly(files, args.photos)]})

    print(
        f"model={settings.openai_model} reasoning={settings.openai_reasoning_effort} "
        f"max_edge={settings.image_max_edge} detail={settings.image_detail} level={args.level}"
    )
    server = create_server(settings)
    t0 = time.perf_counter()
    async with Client(server, read_timeout_seconds=600) as client:
        r = await client.call_tool("assess_batch", {"requests": requests, "level": args.level})
    wall = time.perf_counter() - t0
    if r.is_error:
        print("TOOL ERROR:", r.content[0].text if r.content else r, file=sys.stderr)
        return 1
    out = r.structured_content

    for a in out["assessments"]:
        print(
            f"\n=== {a['area_id']}: {a['status']} / {a['decision']} (min conf {a['confidence']:.2f}) "
            f"tokens={a['usage']['total_tokens']} latency={a['latency_ms']}ms"
        )
        for p in a["photos"]:
            name = Path(p["source"]).name
            size = (
                f"{p['original_width']}x{p['original_height']}->{p['sent_width']}x{p['sent_height']}"
                if p["ok"]
                else p["error"]
            )
            print(f"  photo {p['index']}: {name} [{size}] {p.get('description') or ''}")
        for i in a["items"]:
            print(f"  - {i['item_id']:<28} {i['status']:<16} conf={i['confidence']:.2f} {i['decision']}")
            print(f"      {i['observations']}")
            if i.get("remediation"):
                print(f"      remediation: {i['remediation']}")
            if i.get("additional_info_needed"):
                print(f"      need: {i['additional_info_needed']}")
            for m in i.get("estimated_measurements", []):
                print(f"      est: {m['quantity']} ~ {m['estimate']} (ref: {m['reference']})")
        for e in a["errors"]:
            print(f"  ERROR: {e}")

    s = out["summary"]
    print(
        f"\nSUMMARY overall={s['overall_status']} decision={s['decision']} "
        f"designation_ready={s['designation_ready']} counts={s['status_counts']}"
    )
    print(f"usage={s['usage']} wall_time={wall:.1f}s")
    if args.json:
        args.json.write_text(json.dumps(out, indent=2))
        print(f"wrote {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
