from pathlib import Path

import pytest

from tests.conftest import FakeProvider
from wfph_mcp.aggregate import eligibility_checks, overall_eligibility, summarize_property
from wfph_mcp.assess import Assessor, decide, roll_up
from wfph_mcp.config import Settings
from wfph_mcp.providers.base import ProviderError
from wfph_mcp.rules import load_catalog

CAT = load_catalog()


def paths(photo_dir: Path, n: int = 3) -> list[str]:
    return [str(photo_dir / f"p{i}.jpg") for i in range(n)]


def test_decide_asymmetric_thresholds():
    item = CAT.area("zone_0_5").items[0]
    assert decide("compliant", 0.80, item, 0.7, 0.85)[0] == "needs_human_review"
    assert decide("compliant", 0.90, item, 0.7, 0.85)[0] == "auto_accepted"
    assert decide("non_compliant", 0.80, item, 0.7, 0.85)[0] == "auto_accepted"
    assert decide("non_compliant", 0.60, item, 0.7, 0.85)[0] == "needs_human_review"


def test_decide_unverifiable_compliant_needs_review():
    item = next(i for a in CAT.areas for i in a.items if i.photo_verifiable == "no")
    decision, reasons = decide("compliant", 0.99, item, 0.7, 0.85)
    assert decision == "needs_human_review" and "documentation" in reasons[0]


def test_roll_up():
    assert roll_up(["compliant", "not_applicable"]) == "compliant"
    assert roll_up(["compliant", "needs_changes", "needs_more_info"]) == "needs_changes"
    assert roll_up(["not_applicable", "not_applicable"]) == "not_applicable"
    assert roll_up(["compliant", "non_compliant"]) == "non_compliant"


def test_threshold_override_keeps_margin():
    s = Settings(_env_file=None)
    assert s.thresholds(0.5) == (0.5, pytest.approx(0.65))
    assert s.thresholds(0.95)[1] == 0.99


async def test_assess_area_all_compliant(settings, photo_dir):
    prov = FakeProvider()
    a = await Assessor(settings, CAT, prov).assess_area("zone_0_5", paths(photo_dir))
    assert a.status == "compliant" and a.decision == "auto_accepted"
    assert len(prov.requests) == 1 and len(prov.requests[0].images) == 3  # joint call
    assert {i.item_id for i in a.items} == {i.id for i in CAT.area("zone_0_5").items_for_level("essential")}
    assert all(i.evidence_photo_indices == [1] for i in a.items)  # out-of-range index dropped
    assert a.usage.total_tokens == 15 and a.model == "fake-model"
    assert all(p.ok and p.sent_width == 400 for p in a.photos)


async def test_missing_item_becomes_needs_more_info(settings, photo_dir):
    prov = FakeProvider(omit={"z05_vehicles"})
    a = await Assessor(settings, CAT, prov).assess_area("zone_0_5", paths(photo_dir))
    item = next(i for i in a.items if i.item_id == "z05_vehicles")
    assert item.status == "needs_more_info" and item.confidence == 0 and item.decision == "needs_human_review"
    assert a.status == "needs_more_info" and a.decision == "needs_human_review"
    assert any(r.startswith("z05_vehicles") for r in a.info_requests)


async def test_non_compliant_gets_catalog_remediation(settings, photo_dir):
    prov = FakeProvider(overrides={"wb_grade": ("non_compliant", 0.9)})
    a = await Assessor(settings, CAT, prov).assess_area("wall_base_6in", paths(photo_dir, 1))
    item = next(i for i in a.items if i.item_id == "wb_grade")
    assert item.remediation and a.status == "non_compliant"
    assert a.remediation_actions and a.remediation_actions[0].startswith("wb_grade")


async def test_item_ids_subset_and_validation(settings, photo_dir):
    asr = Assessor(settings, CAT, FakeProvider())
    a = await asr.assess_area("roof", paths(photo_dir, 1), item_ids=["roof_debris"])
    assert [i.item_id for i in a.items] == ["roof_debris"]
    with pytest.raises(ValueError):
        await asr.assess_area("roof", paths(photo_dir, 1), item_ids=["nope"])
    with pytest.raises(KeyError):
        await asr.assess_area("nope", paths(photo_dir, 1))


async def test_failed_photos_reported_and_skipped(settings, photo_dir):
    prov = FakeProvider()
    refs = [str(photo_dir / "p0.jpg"), str(photo_dir / "missing.jpg"), "https://127.0.0.1/x.jpg"]
    a = await Assessor(settings, CAT, prov).assess_area("roof", refs)
    assert len(prov.requests[0].images) == 1
    assert [p.ok for p in a.photos] == [True, False, False]
    assert len(a.errors) == 2


async def test_photo_index_remapping(settings, photo_dir):
    prov = FakeProvider()
    refs = [str(photo_dir / "missing.jpg"), str(photo_dir / "p0.jpg")]
    a = await Assessor(settings, CAT, prov).assess_area("roof", refs)
    # Model saw only one photo (as Photo 1); it maps back to original index 2.
    assert all(i.evidence_photo_indices == [2] for i in a.items)
    assert a.photos[1].description == "d" and a.photos[0].description is None


async def test_no_photos_loaded_skips_provider(settings, photo_dir):
    prov = FakeProvider()
    a = await Assessor(settings, CAT, prov).assess_area("roof", [str(photo_dir / "missing.jpg")])
    assert not prov.requests
    assert a.status == "needs_more_info" and a.decision == "needs_human_review"


async def test_provider_error_is_contained(settings, photo_dir):
    class Boom(FakeProvider):
        async def assess(self, request):
            raise ProviderError("boom")

    a = await Assessor(settings, CAT, Boom()).assess_area("roof", paths(photo_dir, 1))
    assert "boom" in a.errors[0] and a.decision == "needs_human_review"


async def test_too_many_photos(settings, photo_dir):
    s = settings.model_copy(update={"max_photos_per_call": 2})
    with pytest.raises(ValueError, match="exceeds"):
        await Assessor(s, CAT, FakeProvider()).assess_area("roof", paths(photo_dir, 3))


async def test_summarize_property(settings, photo_dir):
    # Items not verifiable from photos would force human review if "compliant"; mark them N/A here.
    unverifiable = {
        i.id: ("not_applicable", 0.95) for a in CAT.areas for i in a.items if i.photo_verifiable == "no"
    }
    asr = Assessor(settings, CAT, FakeProvider(overrides=unverifiable))
    required = [a.id for a in CAT.areas_for_level("essential")]
    results = [await asr.assess_area(a, paths(photo_dir, 1)) for a in required]
    s = summarize_property(results, "essential", CAT)
    assert s.designation_ready and s.overall_status == "compliant" and not s.missing_areas
    assert s.usage.total_tokens == 15 * len(required)

    partial = summarize_property(results[:2], "essential", CAT)
    assert not partial.designation_ready and partial.overall_status == "needs_more_info"
    assert set(partial.missing_areas) == set(required[2:])

    bad = await Assessor(
        settings, CAT, FakeProvider(overrides={"roof_debris": ("needs_changes", 0.9)})
    ).assess_area("roof", paths(photo_dir, 1))
    s2 = summarize_property([*results, bad], "essential", CAT)  # latest roof assessment wins
    assert s2.overall_status == "needs_changes" and not s2.designation_ready
    assert any("roof/roof_debris" in r for r in s2.remediation_actions)


def test_eligibility_rules():
    base = dict(
        state="CA",
        program_states=["CA"],
        dwelling_type="single_family_detached",
        stories_above_grade=2,
        year_built=None,
        has_managing_entity=None,
        all_owners_participate=None,
        under_construction=False,
    )
    res = lambda **kw: overall_eligibility([c.result for c in eligibility_checks(**{**base, **kw})])  # noqa: E731
    assert res() == "eligible"
    assert res(state="NY") == "not_eligible"
    assert res(stories_above_grade=4) == "case_by_case"
    assert res(dwelling_type="condominium") == "not_eligible"
    assert res(dwelling_type="manufactured", year_built=1990) == "not_eligible"
    assert res(dwelling_type="manufactured", year_built=2001) == "eligible"
    assert res(dwelling_type="manufactured") == "needs_more_info"
    assert res(dwelling_type="attached_unit") == "case_by_case"
    assert res(dwelling_type="attached_unit", has_managing_entity=True) == "not_eligible"
    assert res(under_construction=True) == "not_eligible"
    assert res(under_construction=None) == "needs_more_info"
