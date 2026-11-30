import argparse
import asyncio
import json
import os
from pathlib import Path

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--area", default="wall_base_6in")
    parser.add_argument("--level", choices=("essential", "enhanced"), default="essential")
    parser.add_argument("--context")
    parser.add_argument("photos", nargs="*", help="Local paths or HTTPS URLs")
    args = parser.parse_args()

    token = os.environ.get("WFPH_HTTP_BEARER_TOKEN")
    if not token:
        raise SystemExit("Set WFPH_HTTP_BEARER_TOKEN to the same value as the server.")

    payload = {"area_id": args.area, "level": args.level}
    tool = "get_area_requirements"
    if args.photos:
        tool = "assess_area"
        payload["photo_urls"] = [
            photo if photo.startswith(("https://", "file://"))
            else Path(photo).expanduser().resolve().as_uri()
            for photo in args.photos
        ]
        if args.context:
            payload["context"] = args.context

    async with httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {token}"}, timeout=300, trust_env=False
    ) as http:
        transport = streamable_http_client("http://127.0.0.1:8000/mcp", http_client=http)
        async with Client(transport, read_timeout_seconds=300) as client:
            result = await client.call_tool(tool, payload)

    if result.is_error:
        raise SystemExit(result.model_dump_json(indent=2))
    print(json.dumps(result.structured_content, indent=2))


if __name__ == "__main__":
    asyncio.run(main())