from pathlib import Path

import pytest
from mcp import Client

from tests.conftest import FakeProvider
from wfph_mcp.server import create_server


@pytest.fixture
def server(settings):
    return create_server(settings, provider=FakeProvider())


async def test_tools_listed(server):
    async with Client(server) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    assert names == {
        "list_areas",
        "get_area_requirements",
        "assess_area",
        "assess_batch",
        "check_eligibility",
        "summarize_property",
    }


async def test_list_and_requirements(server):
    async with Client(server) as c:
        r = await c.call_tool("list_areas", {"level": "essential"})
        ids = [a["id"] for a in r.structured_content["areas"]]
        assert "zone_0_5" in ids and "windows" not in ids
        r = await c.call_tool("get_area_requirements", {"area_id": "vents", "level": "enhanced"})
        assert any(i["id"] == "vent_forced_air_nc" for i in r.structured_content["items"])
        r = await c.call_tool("get_area_requirements", {"area_id": "bogus"})
        assert r.is_error and "Unknown area_id" in r.content[0].text


async def test_assess_area_and_summary_roundtrip(server, photo_dir: Path):
    photos = [str(photo_dir / "p0.jpg"), str(photo_dir / "p1.jpg")]
    async with Client(server) as c:
        r = await c.call_tool("assess_area", {"area_id": "roof", "photo_urls": photos})
        assert not r.is_error
        a = r.structured_content
        assert a["status"] == "compliant" and len(a["photos"]) == 2
        r = await c.call_tool("summarize_property", {"assessments": [a]})
        s = r.structured_content
        assert not s["designation_ready"] and "zone_0_5" in s["missing_areas"]


async def test_assess_batch(server, photo_dir: Path):
    p = str(photo_dir / "p0.jpg")
    async with Client(server) as c:
        r = await c.call_tool(
            "assess_batch",
            {
                "requests": [
                    {"area_id": "roof", "photo_urls": [p]},
                    {"area_id": "vents", "photo_urls": [p]},
                ]
            },
        )
        out = r.structured_content
    assert [a["area_id"] for a in out["assessments"]] == ["roof", "vents"]
    assert out["summary"]["overall_status"] == "needs_more_info"  # other areas missing


async def test_assess_area_errors(server, photo_dir: Path):
    async with Client(server) as c:
        r = await c.call_tool("assess_area", {"area_id": "nope", "photo_urls": [str(photo_dir / "p0.jpg")]})
        assert r.is_error
        r = await c.call_tool("assess_area", {"area_id": "roof", "photo_urls": []})
        assert r.is_error


async def test_check_eligibility_with_photos(server, photo_dir: Path):
    async with Client(server) as c:
        r = await c.call_tool(
            "check_eligibility",
            {
                "state": "co",
                "dwelling_type": "single_family_detached",
                "stories_above_grade": 2,
                "under_construction": False,
                "photo_urls": [str(photo_dir / "p0.jpg")],
            },
        )
    out = r.structured_content
    assert out["eligibility"] == "eligible"
    assert out["photo_assessment"]["area_id"] == "eligibility"
