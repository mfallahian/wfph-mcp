"""Rules catalog: typed loader for ``data/rules.yaml``."""

from __future__ import annotations

from functools import lru_cache
from importlib.resources import files
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

Level = Literal["essential", "enhanced"]
PhotoVerifiable = Literal["yes", "partial", "no"]

LEVEL_ORDER: dict[str, int] = {"essential": 0, "enhanced": 1}


class RuleItem(BaseModel):
    id: str
    title: str
    level: Level
    requirement: str
    visual_cues: list[str] = Field(default_factory=list)
    measurement_hints: list[str] = Field(default_factory=list)
    exceptions: list[str] = Field(default_factory=list)
    remediation: str
    photo_verifiable: PhotoVerifiable
    evidence_needed: str = ""
    source_refs: list[str] = Field(default_factory=list)
    supersedes: list[str] = Field(default_factory=list)


class Area(BaseModel):
    id: str
    name: str
    description: str
    photo_guidance: str = ""
    items: list[RuleItem]

    @property
    def min_level(self) -> Level:
        return min((i.level for i in self.items), key=LEVEL_ORDER.__getitem__)

    def items_for_level(self, level: Level) -> list[RuleItem]:
        """Items that apply at ``level`` (enhanced includes essential, minus superseded items)."""
        selected = [i for i in self.items if LEVEL_ORDER[i.level] <= LEVEL_ORDER[level]]
        superseded = {s for i in selected for s in i.supersedes}
        return [i for i in selected if i.id not in superseded]


class Catalog(BaseModel):
    version: str
    standard: str
    measurement_references: list[str]
    statuses: dict[str, str]
    photo_categories: dict[str, list[str]]
    areas: list[Area]

    @model_validator(mode="after")
    def _validate(self) -> Catalog:
        area_ids = [a.id for a in self.areas]
        if len(set(area_ids)) != len(area_ids):
            raise ValueError("duplicate area ids")
        item_ids = [i.id for a in self.areas for i in a.items]
        if len(set(item_ids)) != len(item_ids):
            raise ValueError("duplicate item ids")
        known_items = set(item_ids)
        for a in self.areas:
            for i in a.items:
                for s in i.supersedes:
                    if s not in known_items:
                        raise ValueError(f"{i.id} supersedes unknown item {s}")
        for cat, areas in self.photo_categories.items():
            for a in areas:
                if a not in area_ids:
                    raise ValueError(f"photo category {cat!r} maps to unknown area {a}")
        return self

    def area(self, area_id: str) -> Area:
        for a in self.areas:
            if a.id == area_id:
                return a
        raise KeyError(f"Unknown area_id {area_id!r}. Valid: {', '.join(a.id for a in self.areas)}")

    def areas_for_level(self, level: Level) -> list[Area]:
        """Assessable areas for a designation level (eligibility excluded)."""
        return [a for a in self.areas if a.id != "eligibility" and a.items_for_level(level)]

    def areas_for_photo_category(self, category: str) -> list[str]:
        key = category.strip().lower()
        for cat, areas in self.photo_categories.items():
            if cat.lower() == key:
                return list(areas)
        return []

    def categories_for_area(self, area_id: str) -> list[str]:
        return [c for c, areas in self.photo_categories.items() if area_id in areas]


@lru_cache
def load_catalog() -> Catalog:
    text = files("wfph_mcp").joinpath("data/rules.yaml").read_text(encoding="utf-8")
    return Catalog.model_validate(yaml.safe_load(text))
