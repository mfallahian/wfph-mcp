"""Helpers for IBHS-style photo folders (one sub-folder per photo category)."""

from __future__ import annotations

from pathlib import Path

from .rules import Catalog

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".gif"}


def collect_category_photos(root: Path) -> dict[str, list[Path]]:
    """Map each category folder name under ``root`` to its sorted image files (videos/PDFs ignored)."""
    out: dict[str, list[Path]] = {}
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        files = sorted(f for f in d.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_SUFFIXES)
        if files:
            out[d.name] = files
    return out


def photos_for_area(
    catalog: Catalog,
    by_category: dict[str, list[Path]],
    area_id: str,
    *,
    primary_only: bool = True,
) -> list[Path]:
    """Photos from categories that feed ``area_id`` (by default only where it is the primary area)."""
    photos: list[Path] = []
    for cat, files in by_category.items():
        areas = catalog.areas_for_photo_category(cat)
        if (areas and areas[0] == area_id) or (not primary_only and area_id in areas):
            photos.extend(files)
    return photos


def sample_evenly(items: list[Path], n: int) -> list[Path]:
    if n >= len(items):
        return list(items)
    step = len(items) / n
    return [items[int(i * step)] for i in range(n)]
