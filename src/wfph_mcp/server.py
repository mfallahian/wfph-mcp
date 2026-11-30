"""MCP server exposing WFPH photo-assessment tools."""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from .aggregate import DWELLING_TYPES, eligibility_checks, overall_eligibility, summarize_property
from .assess import Assessor
from .config import Settings, get_settings
from .fetch import PhotoFetcher
from .models import AreaAssessment, BatchResult, EligibilityResult, LevelName, PropertySummary
from .providers import VisionProvider, build_provider
from .rules import Catalog, load_catalog

log = logging.getLogger(__name__)

INSTRUCTIONS = """\
Assess residential property photos against the IBHS Wildfire Prepared Home (WFPH) standard
(Essential = TS "Base", Enhanced = TS "Plus").
Typical flow: list_areas -> (optional) get_area_requirements -> assess_area for each area with the photos
that show it (all photos for an area are judged together) or assess_batch -> summarize_property.
check_eligibility covers state/dwelling type/stories/construction.
Each item returns a status (compliant, non_compliant, needs_changes, needs_more_info, not_applicable),
a confidence and a decision (auto_accepted / needs_human_review). Photo inputs are HTTPS URLs.
"""

RO = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)
ASSESS = ToolAnnotations(readOnlyHint=True, idempotentHint=False, openWorldHint=True)


class AreaInfo(BaseModel):
    id: str
    name: str
    description: str
    photo_guidance: str
    essential_items: int
    enhanced_items: int
    photo_categories: list[str] = Field(
        description="IBHS photo categories (folder names) that feed this area."
    )


class AreaList(BaseModel):
    level: LevelName | None
    areas: list[AreaInfo]
    photo_categories: dict[str, list[str]] = Field(description="IBHS photo category -> catalog area ids.")
    statuses: dict[str, str]
    standard: str
    catalog_version: str


class RequirementItem(BaseModel):
    id: str
    title: str
    level: LevelName
    requirement: str
    visual_cues: list[str]
    measurement_hints: list[str]
    exceptions: list[str]
    remediation: str
    photo_verifiable: str
    evidence_needed: str
    source_refs: list[str]


class AreaRequirements(BaseModel):
    area_id: str
    name: str
    description: str
    photo_guidance: str
    level: LevelName
    photo_categories: list[str]
    items: list[RequirementItem]


class AreaRequest(BaseModel):
    area_id: str
    photo_urls: list[str] = Field(min_length=1)
    context: str | None = None
    item_ids: list[str] | None = None


def create_server(
    settings: Settings | None = None,
    provider: VisionProvider | None = None,
    fetcher: PhotoFetcher | None = None,
    catalog: Catalog | None = None,
) -> MCPServer:
    settings = settings or get_settings()
    catalog = catalog or load_catalog()
    state: dict[str, Any] = {}

    def assessor() -> Assessor:
        if "assessor" not in state:
            state["assessor"] = Assessor(settings, catalog, provider or build_provider(settings), fetcher)
        return state["assessor"]

    server = MCPServer(
        name="wfph-mcp", instructions=INSTRUCTIONS, version="0.1.0", log_level=settings.log_level
    )

    @server.tool(annotations=RO)
    def list_areas(
        level: Annotated[
            LevelName | None, Field(description="Filter to areas with items at this level.")
        ] = None,
    ) -> AreaList:
        """List assessable WFPH areas, item counts per level, and the IBHS photo-category mapping."""
        areas = catalog.areas if level is None else [a for a in catalog.areas if a.items_for_level(level)]
        return AreaList(
            level=level,
            areas=[
                AreaInfo(
                    id=a.id,
                    name=a.name,
                    description=a.description.strip(),
                    photo_guidance=a.photo_guidance,
                    essential_items=len(a.items_for_level("essential")),
                    enhanced_items=len(a.items_for_level("enhanced")),
                    photo_categories=catalog.categories_for_area(a.id),
                )
                for a in areas
            ],
            photo_categories=catalog.photo_categories,
            statuses=catalog.statuses,
            standard=catalog.standard,
            catalog_version=catalog.version,
        )

    @server.tool(annotations=RO)
    def get_area_requirements(
        area_id: Annotated[str, Field(description="Area id from list_areas, e.g. 'zone_0_5'.")],
        level: Annotated[
            LevelName, Field(description="essential or enhanced (enhanced includes essential).")
        ] = "essential",
    ) -> AreaRequirements:
        """Return an area's requirement items at a level (visual cues, measurement hints, remediation)."""
        try:
            area = catalog.area(area_id)
        except KeyError as e:
            raise ToolError(str(e.args[0])) from e
        return AreaRequirements(
            area_id=area.id,
            name=area.name,
            description=area.description.strip(),
            photo_guidance=area.photo_guidance,
            level=level,
            photo_categories=catalog.categories_for_area(area.id),
            items=[
                RequirementItem(**i.model_dump(exclude={"supersedes"})) for i in area.items_for_level(level)
            ],
        )

    async def _assess(req: AreaRequest, level: LevelName, threshold: float | None) -> AreaAssessment:
        try:
            return await assessor().assess_area(
                req.area_id,
                req.photo_urls,
                level=level,
                context=req.context,
                item_ids=req.item_ids,
                confidence_threshold=threshold,
            )
        except (KeyError, ValueError) as e:
            raise ToolError(str(e.args[0]) if e.args else str(e)) from e

    @server.tool(annotations=ASSESS)
    async def assess_area(
        area_id: Annotated[
            str, Field(description="Area id from list_areas, e.g. 'zone_0_5', 'roof', 'vents'.")
        ],
        photo_urls: Annotated[
            list[str],
            Field(min_length=1, description="HTTPS URLs of photos showing this area; judged jointly."),
        ],
        level: Annotated[LevelName, Field(description="Designation level.")] = "essential",
        context: Annotated[
            str | None, Field(description="Optional notes, e.g. 'roof is Class A per permit', 'no gutters'.")
        ] = None,
        item_ids: Annotated[
            list[str] | None,
            Field(description="Optional subset of item ids to assess (default: all at level)."),
        ] = None,
        confidence_threshold: Annotated[
            float | None,
            Field(
                ge=0,
                le=1,
                description="Override base auto-accept threshold; compliant threshold keeps its "
                "configured margin above it.",
            ),
        ] = None,
    ) -> AreaAssessment:
        """Assess one area of a property from one or more photos (judged together in one model call).

        Returns per-item status, confidence, decision, observations, remediation and info requests.
        """
        return await _assess(
            AreaRequest(area_id=area_id, photo_urls=photo_urls, context=context, item_ids=item_ids),
            level,
            confidence_threshold,
        )

    @server.tool(annotations=ASSESS)
    async def assess_batch(
        requests: Annotated[
            list[AreaRequest], Field(min_length=1, description="One entry per area: area_id, photo_urls, ...")
        ],
        level: Annotated[LevelName, Field(description="Designation level.")] = "essential",
        confidence_threshold: Annotated[float | None, Field(ge=0, le=1)] = None,
    ) -> BatchResult:
        """Assess several areas concurrently and return each assessment plus a property summary."""
        results = await asyncio.gather(*(_assess(r, level, confidence_threshold) for r in requests))
        return BatchResult(
            assessments=list(results), summary=summarize_property(list(results), level, catalog)
        )

    @server.tool(annotations=ASSESS)
    async def check_eligibility(
        state: Annotated[str | None, Field(description="Two-letter US state code, e.g. 'CA'.")] = None,
        dwelling_type: Annotated[
            str | None, Field(description="One of: " + ", ".join(DWELLING_TYPES) + ".")
        ] = None,
        stories_above_grade: Annotated[int | None, Field(ge=1)] = None,
        year_built: Annotated[int | None, Field(description="Required for manufactured homes.")] = None,
        has_managing_entity: Annotated[
            bool | None, Field(description="HOA/condo association controls roof/structure/landscape.")
        ] = None,
        all_owners_participate: Annotated[bool | None, Field(description="For attached units.")] = None,
        under_construction: bool | None = None,
        photo_urls: Annotated[
            list[str] | None,
            Field(
                description="Optional wide-angle photos of all sides to visually check dwelling type, "
                "stories, "
                "foundation and construction status."
            ),
        ] = None,
    ) -> EligibilityResult:
        """Check WFPH program eligibility (TS 1.1.3) deterministically, optionally with a photo check."""
        checks = eligibility_checks(
            state=state,
            program_states=settings.program_states,
            dwelling_type=dwelling_type,
            stories_above_grade=stories_above_grade,
            year_built=year_built,
            has_managing_entity=has_managing_entity,
            all_owners_participate=all_owners_participate,
            under_construction=under_construction,
        )
        photo = None
        notes = ["Program availability changes; confirm at wildfireprepared.org (Resources by State)."]
        if photo_urls:
            photo = await _assess(
                AreaRequest(area_id="eligibility", photo_urls=photo_urls), "essential", None
            )
            if any(i.status == "non_compliant" for i in photo.items):
                notes.append(
                    "Photo assessment flagged a potential eligibility problem; see photo_assessment."
                )
        return EligibilityResult(
            eligibility=overall_eligibility([c.result for c in checks]),
            checks=checks,
            photo_assessment=photo,
            notes=notes,
        )

    @server.tool(name="summarize_property", annotations=RO)
    def summarize_property_tool(
        assessments: Annotated[
            list[AreaAssessment], Field(description="AreaAssessment results from assess_area.")
        ],
        level: LevelName = "essential",
    ) -> PropertySummary:
        """Deterministically roll up area assessments into a property summary (designation readiness)."""
        return summarize_property(assessments, level, catalog)

    return server
