from pathlib import Path

from wfph_mcp.ibhs import collect_category_photos, photos_for_area, sample_evenly
from wfph_mcp.rules import load_catalog


def test_collect_and_map(tmp_path: Path):
    for cat, names in {
        "Six Inch Vertical Photos": ["01.jpg", "02.JPEG", "clip.mov"],
        "Roof Vent Photos": ["01.jpg"],
        "Empty": ["notes.pdf"],
    }.items():
        d = tmp_path / cat
        d.mkdir()
        for n in names:
            (d / n).write_bytes(b"x")
    (tmp_path / "cert.pdf").write_bytes(b"x")

    by_cat = collect_category_photos(tmp_path)
    assert set(by_cat) == {"Six Inch Vertical Photos", "Roof Vent Photos"}
    assert [p.name for p in by_cat["Six Inch Vertical Photos"]] == ["01.jpg", "02.JPEG"]

    cat = load_catalog()
    assert len(photos_for_area(cat, by_cat, "wall_base_6in")) == 2
    assert photos_for_area(cat, by_cat, "roof") == []  # roof is secondary for Roof Vent Photos
    assert len(photos_for_area(cat, by_cat, "roof", primary_only=False)) == 1


def test_sample_evenly():
    items = [Path(str(i)) for i in range(10)]
    assert [p.name for p in sample_evenly(items, 3)] == ["0", "3", "6"]
    assert sample_evenly(items[:2], 5) == items[:2]
