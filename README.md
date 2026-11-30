# wfph-mcp

An MCP server that checks residential property photos against the **IBHS Wildfire Prepared Home (WFPH)**
standard (Technical Standard, December 2025), using a vision LLM (OpenAI by default).

For each area of a property (0–5 ft zone, roof, vents, 6-inch wall base, decks, …) it judges **all
provided photos together**. It then returns a per-requirement status, a confidence score, a decision
(auto-accept or human review), observations, rough measurements, remediation steps and requests for
more information.

> This tool supports evaluators; it is not an IBHS designation. Ratings that photos cannot prove (Class A
> assemblies, ASTM E2886 vents, tempered glass, …) are flagged for documentation or human review.

## Contents

- [Features](#features)
- [Setup](#setup)
- [Configuration](#configuration)
- [Running](#running)
- [Client configuration](#client-configuration)
- [Tools](#tools)
- [Output schema](#output-schema)
- [Confidence & thresholds](#confidence--thresholds)
- [IBHS photo categories → areas](#ibhs-photo-categories--areas)
- [Smoke test, evaluation & calibration](#smoke-test-evaluation--calibration)
- [Development](#development)

## Features

- **Rules catalog** ([src/wfph_mcp/data/rules.yaml](src/wfph_mcp/data/rules.yaml)) built from the
  Technical Standard, the How-To-Prepare checklist, the Home Readiness Assessment and technical bulletins
  TB 2025-01, TB 2026-01 and TB 2026-02 ([docs/](docs/)). It covers 16 areas and two levels:
  **Essential** (TS "Base") and **Enhanced** (TS "Plus", which includes Essential). Each item includes:
  - the requirement and visual cues;
  - rough measurement hints, exceptions and remediation;
  - photo verifiability, the evidence needed and source references.
- **Five statuses:**
  - `compliant`;
  - `non_compliant` (real mitigation work, with remediation);
  - `needs_changes` (a minor quick fix);
  - `needs_more_info` (another photo, a close-up, a document or a clarification);
  - `not_applicable`.
- **Common-sense estimation.** Distances and heights (6 in, 5 ft, 10 ft, 30 ft, 1/8 in mesh) are
  estimated from reference objects such as doors, bricks, siding courses and bins. The model is told
  not to be perfectionist, and not to infer non-compliance from details that simply can't be seen.
- **Asymmetric confidence thresholds.** Auto-accepting `compliant` needs a higher confidence than the
  other statuses.
- **Image normalization on every photo.** Photos are converted to RGB JPEG with EXIF orientation applied.
  JPEG, PNG, WebP, GIF and HEIC/HEIF inputs are supported. Images are downscaled to a configurable long
  edge, re-encoded and stripped of metadata (including GPS EXIF), then sent as base64 data URLs.
- **Safe fetching.**
  - HTTPS only, with SSRF guards: DNS results are checked for private, loopback, link-local and reserved
    addresses, redirect hops are re-validated, and response size is capped.
  - Optional host allowlist.
  - Query strings (signed-URL tokens) are stripped from outputs.
  - Local files are opt-in only, for development.
- **Deterministic code** for the property roll-up (`summarize_property`) and the eligibility rules
  (`check_eligibility`).
- **Transports:** stdio and Streamable HTTP.

## Setup

Requires Python ≥ 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync                      # creates .venv with runtime + dev dependencies
cp .env.example .env         # then set OPENAI_API_KEY (or export it)
```

## Configuration

All settings are environment variables with the `WFPH_` prefix. They can also be set in `.env`; see
[.env.example](.env.example).

| Variable | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | – | OpenAI API key (read by the OpenAI SDK; never logged) |
| `WFPH_OPENAI_MODEL` | `gpt-6-luna` | Vision model (any Responses-API model with image input + structured outputs) |
| `WFPH_OPENAI_REASONING_EFFORT` | `low` | For reasoning models; empty to omit |
| `WFPH_OPENAI_BASE_URL` | – | OpenAI-compatible endpoint |
| `WFPH_IMAGE_MAX_EDGE` | `1600` | Long edge (px) after downscaling |
| `WFPH_IMAGE_JPEG_QUALITY` | `85` | JPEG re-encode quality |
| `WFPH_IMAGE_DETAIL` | `high` | `low` / `high` / `auto` image detail (cost vs. fine detail such as mesh) |
| `WFPH_MAX_PHOTOS_PER_CALL` | `12` | Max photos per `assess_area` call |
| `WFPH_ALLOWED_HOSTS` | (any public) | CSV host allowlist; `example.com` also matches subdomains |
| `WFPH_MAX_IMAGE_BYTES` | 30 MB | Per-photo download cap |
| `WFPH_ALLOW_HTTP` | `false` | Allow plain `http://` (not recommended) |
| `WFPH_ALLOW_LOCAL_FILES` | `false` | Allow local paths / `file://` URIs (development only) |
| `WFPH_LOCAL_FILES_ROOT` | – | Required when local files are allowed; paths must resolve inside it |
| `WFPH_CONFIDENCE_THRESHOLD` | `0.70` | Auto-accept threshold for non-`compliant` findings |
| `WFPH_COMPLIANT_THRESHOLD` | `0.85` | Auto-accept threshold for `compliant` findings (must be ≥ the above) |
| `WFPH_MAX_CONCURRENCY` | `3` | Concurrent model calls |
| `WFPH_PROGRAM_STATES` | AZ,CA,CO,FL,ID,MT,NV,NM,OK,OR,TX,UT,WA,WY | States used by `check_eligibility` (verify at wildfireprepared.org) |
| `WFPH_HTTP_HOST` / `WFPH_HTTP_PORT` | `127.0.0.1` / `8000` | Streamable HTTP bind address |
| `WFPH_HTTP_BEARER_TOKEN` | (required for HTTP) | Shared secret sent by clients as `Authorization: Bearer <token>` |

**Image cost guidance.** Photos are usually 2048–4032 px phone or camera images. A long edge of 1600
(the default) keeps enough detail for siding, mesh and debris. A long edge of 1024 roughly halves image
tokens and was enough for most areas in the smoke test. `detail=low` is very cheap but loses fine
details such as vent mesh and bird stops, so it is not recommended.

## Running

```bash
uv run wfph-mcp                                   # stdio (default)
# First set WFPH_HTTP_BEARER_TOKEN in your environment or .env.
uv run wfph-mcp --transport http --port 8000      # Streamable HTTP at http://127.0.0.1:8000/mcp
```

With Docker (Streamable HTTP on port 8000):

```bash
docker build -t wfph-mcp .
docker run --rm -p 127.0.0.1:8000:8000 -e OPENAI_API_KEY -e WFPH_HTTP_BEARER_TOKEN wfph-mcp
```

**HTTP authentication is mandatory, including on localhost.** Startup fails clearly unless
`WFPH_HTTP_BEARER_TOKEN` contains a non-empty bearer-token value (letters, digits, `-._~+/`, and optional
trailing `=`). Use a unique random secret of at least 32 bytes, generated with a password manager or
`python -c 'import secrets; print(secrets.token_urlsafe(32))'`. Store it in your secret manager or
gitignored `.env`, never in a committed client config. Tokens are compared in constant time and are
not logged. Missing, invalid or incorrect Authorization headers receive `401` with a
`WWW-Authenticate: Bearer` challenge, including on existing sessions.

There is no unauthenticated HTTP mode; use stdio for token-free local access. For remote HTTP access,
terminate TLS at a trusted gateway/reverse proxy and preserve the Authorization header. Gateway
authentication can provide additional per-user policy, but does not disable the server's token check.
This is a pre-shared bearer token, not an OAuth authorization server; configure clients to send the
header directly rather than attempting an OAuth login. Rotate it by updating the server and clients
and restarting the server.

## Client configuration

**Claude Desktop** (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "wfph": {
      "command": "uv",
      "args": ["--directory", "/path/to/wfph-mcp", "run", "wfph-mcp"],
      "env": { "OPENAI_API_KEY": "sk-..." }
    }
  }
}
```

**VS Code** (`.vscode/mcp.json`):

```json
{
  "servers": {
    "wfph": {
      "type": "stdio",
      "command": "uv",
      "args": ["--directory", "${workspaceFolder}", "run", "wfph-mcp"],
      "env": { "OPENAI_API_KEY": "${env:OPENAI_API_KEY}" }
    },
    "wfph-http": {
      "type": "http",
      "url": "http://127.0.0.1:8000/mcp",
      "headers": { "Authorization": "Bearer ${env:WFPH_HTTP_BEARER_TOKEN}" }
    }
  }
}
```

## Tools

| Tool | Purpose |
|---|---|
| `list_areas(level?)` | Areas, item counts per level, IBHS photo-category mapping, status definitions |
| `get_area_requirements(area_id, level="essential")` | Requirement items with visual cues, measurement hints, exceptions, remediation, sources |
| `assess_area(area_id, photo_urls[], level="essential", context?, item_ids?, confidence_threshold?)` | Assess one area from up to `WFPH_MAX_PHOTOS_PER_CALL` photos, **judged jointly in one model call** |
| `assess_batch(requests[], level, confidence_threshold?)` | Several areas concurrently (`{area_id, photo_urls, context?, item_ids?}` each) + property summary |
| `check_eligibility(state?, dwelling_type?, stories_above_grade?, year_built?, has_managing_entity?, all_owners_participate?, under_construction?, photo_urls?)` | Deterministic TS 1.1.3 checks, plus an optional photo check of dwelling type, stories, foundation and construction |
| `summarize_property(assessments[], level)` | Deterministic roll-up of `assess_area` results (latest per area wins) |

**Areas.** Each area is listed with its number of Essential / Enhanced items.

| Area | Essential | Enhanced |
|---|---|---|
| `eligibility` | 4 | 4 |
| `zone_0_5` | 6 | 6 |
| `zone_5_30` | 6 | 6 |
| `large_items` | 4 | 4 |
| `roof` | 4 | 4 |
| `gutters` | 2 | 3 |
| `vents` | 4 | 5 |
| `wall_base_6in` | 2 | 2 |
| `decks` | 8 | 10 |
| `overhead_structures` | 4 | 3 |
| `accessory_structures` | 3 | 2 |
| `fences` | – | 1 |
| `eaves_soffits` | – | 2 |
| `exterior_walls` | – | 3 |
| `windows` | – | 2 |
| `doors` | – | 3 |

Some Enhanced items *supersede* Essential ones. For example, the enhanced noncombustible overhead
structure replaces the Essential item for that structure.

**`dwelling_type` values:** `single_family_detached`, `modular`, `manufactured` (needs `year_built`;
must be after July 1994), `attached_unit` (case-by-case), `condominium`, `multifamily_rental`,
`mobile_home`, `commercial`, `mixed_use`.

**Tips for callers:**
- Send only photos that show the area.
- Use `context` for facts the photos can't show, such as "roof is Class A per permit" or "no gutters on
  this house". Context is treated as a claim to check against the photos.
- When an item comes back `needs_more_info`, send the requested close-up and re-assess with `item_ids`
  limited to that item.

## Output schema

`assess_area` returns an `AreaAssessment`. The example below is trimmed:

```jsonc
{
  "area_id": "vents", "area_name": "...", "level": "essential",
  "status": "needs_more_info",           // worst item status; all not_applicable -> not_applicable
  "decision": "needs_human_review",      // any item needing review -> area needs review
  "confidence": 0.45,                    // minimum item confidence
  "items": [{
    "item_id": "vent_ember_protection", "title": "...", "level": "essential",
    "status": "needs_more_info", "confidence": 0.45,
    "decision": "needs_human_review", "review_reasons": ["confidence 0.45 below threshold 0.70"],
    "observations": "...", "issues": [],
    "remediation": null,                 // set for non_compliant / needs_changes
    "additional_info_needed": "Close-up (within ~2-3 ft) of the gable vents ...",
    "evidence_photo_indices": [1, 2],    // 1-based indices into photo_urls
    "estimated_measurements": [{"quantity": "...", "estimate": "~1/8 in", "reference": "screw head"}],
    "photo_verifiable": "partial", "source_refs": ["TS 2.1.3", "CL 8a", "RA 7a"]
  }],
  "photos": [{"index": 1, "source": "https://host/path.jpg", "ok": true,
              "original_width": 4032, "original_height": 3024, "sent_width": 1600, "sent_height": 1200,
              "sent_bytes": 312000, "relevant": true, "description": "..."}],
  "remediation_actions": ["item_id: ..."], "info_requests": ["item_id: ..."],
  "notes": "...", "thresholds": {"base": 0.7, "compliant": 0.85},
  "provider": "openai", "model": "gpt-6-luna-...",
  "usage": {"input_tokens": 5000, "output_tokens": 1300, "total_tokens": 6300},
  "latency_ms": 14000, "errors": []
}
```

Photos that fail to load are reported in `photos[].error` and `errors`, and the remaining photos are
still assessed. If the vision provider fails, every item becomes `needs_more_info` with confidence 0
and `needs_human_review`; the tool call itself does not fail.

`summarize_property` (and `assess_batch.summary`) return a `PropertySummary` with these fields:

- `overall_status`;
- `designation_ready`: true only when every required area for the level was assessed and every item is
  `compliant` or `not_applicable` and auto-accepted;
- `decision` and `missing_areas`;
- `status_counts`;
- `remediation_actions` and `info_requests`, prefixed with `[area/item]`;
- `items_needing_review`;
- `usage`, the summed token usage.

## Confidence & thresholds

Each item's `confidence` is the model's estimate of how likely its status is correct. The decision is
made as follows:

- `compliant`: auto-accepted if confidence ≥ `WFPH_COMPLIANT_THRESHOLD` (default 0.85).
- Any other status: auto-accepted if confidence ≥ `WFPH_CONFIDENCE_THRESHOLD` (default 0.70).
- `compliant` on an item marked `photo_verifiable: no` always needs human review, because documentation
  is required.
- Below the threshold, the item becomes `needs_human_review`.

The thresholds are asymmetric because a wrong "compliant" is the costly error: it lets an unmitigated
home through. A wrong flag only costs a reviewer a look. The per-call `confidence_threshold` overrides
the base threshold, and the compliant threshold keeps its configured margin above it.

LLM confidences are only roughly calibrated. Treat the defaults as starting points, then tune them on
labeled data with `eval/calibrate.py`. It picks the lowest threshold that reaches a target precision,
separately for `compliant` and for other statuses. Suggested ranges:

- Conservative (pilot): 0.80 / 0.92.
- Default: 0.70 / 0.85.
- High throughput, only after calibration: 0.60 / 0.80.

## IBHS photo categories → areas

IBHS submissions organize photos into category folders. `list_areas` returns this mapping (from
`photo_categories` in the catalog), and [src/wfph_mcp/ibhs.py](src/wfph_mcp/ibhs.py) has helpers to
collect photos per area. The first area listed is the primary one.

| IBHS category | Areas |
|---|---|
| 0-5 Feet Photos | zone_0_5, wall_base_6in, vents, decks |
| 5-30 Feet Photos | zone_5_30, large_items, accessory_structures, fences |
| Six Inch Vertical Photos | wall_base_6in |
| Home Exterior Vent Photos | vents |
| Roof Vent Photos | vents, roof |
| Roof Cover Material Photos | roof |
| Gutter and Downspout Photos | gutters |
| Eave and Soffit Photos | eaves_soffits, vents |
| Siding Material Photos | exterior_walls, wall_base_6in |
| Windows Photos | windows |
| Doors Photos | doors |
| Decks Photos | decks, overhead_structures |
| Structures Outbuildings Photos | accessory_structures, overhead_structures |
| Front / Back / Left Side / Right Side Of Home Wide Angle Photo | eligibility, zone_0_5, zone_5_30, roof |
| Misc Photos | (route manually) |

## Smoke test, evaluation & calibration

**Real smoke test.** This test uses OpenAI and requires `OPENAI_API_KEY`. It runs the MCP tools through
an in-process MCP client on `example_data/WFP24003810`, which is gitignored. Local files are enabled
just for the run, and images are capped at 1024 px.

```bash
uv run python scripts/smoke_test.py                       # zone_0_5, wall_base_6in, roof, vents; 4 photos each
uv run python scripts/smoke_test.py --areas roof --photos 3 --json /tmp/out.json
```

A typical run costs about 27k tokens and takes about 25 s for 4 areas × 4 photos with `gpt-6-luna`.

**Evaluation.**

1. Label cases (area, photos and expected status per item); see
   [eval/cases.example.yaml](eval/cases.example.yaml).
2. Run them: `uv run python eval/run_eval.py cases.yaml --out eval/results/run.jsonl [--repeat 3]`.
3. Calibrate: `uv run python eval/calibrate.py eval/results/run.jsonl --target-compliant 0.97 --target-other 0.90`.
   This prints a confusion table, a reliability table and the recommended thresholds.

## Development

```bash
uv run pytest            # unit tests (mocked provider; no network)
uv run ruff check . && uv run ruff format --check .
```

Layout:

- `src/wfph_mcp/`
  - `server.py`: MCP tools
  - `http.py`: authenticated HTTP app factory (`create_http_app`); use this rather than the SDK's raw app
  - `assess.py`: fetch → normalize → joint model call → decisions and roll-up
  - `prompt.py`
  - `images.py`
  - `fetch.py`
  - `providers/`: the `VisionProvider` interface and the OpenAI Responses API implementation, which
    uses strict structured outputs
  - `aggregate.py`: property summary and eligibility
  - `rules.py` and `data/rules.yaml`
  - `ibhs.py`
- `tests/`, `scripts/`, `eval/`

**Adding a provider.** Implement `VisionProvider.assess(VisionRequest) -> VisionResult` (see
`providers/base.py`), then register it in `providers.build_provider`.
