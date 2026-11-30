from wfph_mcp.rules import load_catalog

EXPECTED_AREAS = {
    "eligibility",
    "zone_0_5",
    "zone_5_30",
    "large_items",
    "roof",
    "gutters",
    "vents",
    "wall_base_6in",
    "decks",
    "overhead_structures",
    "accessory_structures",
    "fences",
    "eaves_soffits",
    "exterior_walls",
    "windows",
    "doors",
}


def test_catalog_loads_with_all_areas():
    cat = load_catalog()
    assert {a.id for a in cat.areas} == EXPECTED_AREAS
    assert set(cat.statuses) == {
        "compliant",
        "non_compliant",
        "needs_changes",
        "needs_more_info",
        "not_applicable",
    }


def test_every_item_is_complete():
    for area in load_catalog().areas:
        assert area.items, area.id
        for item in area.items:
            assert item.requirement.strip() and item.remediation.strip(), item.id
            assert item.source_refs, f"{item.id} missing source_refs"
            assert item.photo_verifiable in ("yes", "partial", "no")


def test_enhanced_includes_essential_and_respects_supersedes():
    cat = load_catalog()
    for area in cat.areas:
        ess = {i.id for i in area.items_for_level("essential")}
        enh = {i.id for i in area.items_for_level("enhanced")}
        superseded = {s for i in area.items if i.level == "enhanced" for s in i.supersedes}
        assert ess - superseded <= enh
        assert not (enh & superseded)
    assert not cat.area("windows").items_for_level("essential")
    assert cat.area("windows").items_for_level("enhanced")


def test_core_essential_areas_present():
    ids = {a.id for a in load_catalog().areas_for_level("essential")}
    assert {"zone_0_5", "zone_5_30", "roof", "vents", "wall_base_6in", "decks"} <= ids
    assert "eligibility" not in ids
    assert "windows" not in ids


def test_photo_categories_mapping():
    cat = load_catalog()
    assert cat.areas_for_photo_category("six inch vertical photos") == ["wall_base_6in"]
    assert cat.areas_for_photo_category("Roof Cover Material Photos")[0] == "roof"
    assert "Home Exterior Vent Photos" in cat.categories_for_area("vents")
    assert cat.areas_for_photo_category("unknown") == []
