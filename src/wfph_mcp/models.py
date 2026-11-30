"""Pydantic models for LLM structured output and MCP tool results."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Status = Literal["compliant", "non_compliant", "needs_changes", "needs_more_info", "not_applicable"]
Decision = Literal["auto_accepted", "needs_human_review"]
LevelName = Literal["essential", "enhanced"]

# Severity ordering used for roll-ups (higher = worse).
STATUS_SEVERITY: dict[str, int] = {
    "not_applicable": 0,
    "compliant": 1,
    "needs_more_info": 2,
    "needs_changes": 3,
    "non_compliant": 4,
}


# ---------------------------------------------------------------- LLM structured output (strict schema)
class MeasurementEstimate(BaseModel):
    quantity: str = Field(description="What was estimated, e.g. 'noncombustible band height at wall base'.")
    estimate: str = Field(description="Rough estimate with unit, e.g. '~8 in', '~4-5 ft'.")
    reference: str = Field(description="Reference object used for scale, or 'none'.")


class LLMItemFinding(BaseModel):
    item_id: str
    status: Status
    confidence: float = Field(description="0.0-1.0 calibrated probability that the status is correct.")
    observations: str = Field(description="What is visible in the photos that supports the status.")
    issues: list[str] = Field(description="Specific problems found (empty if none).")
    remediation: str | None = Field(description="Concrete fix for non_compliant/needs_changes, else null.")
    additional_info_needed: str | None = Field(
        description="For needs_more_info: the exact photo/close-up/document/clarification needed, else null."
    )
    evidence_photo_indices: list[int] = Field(
        description="1-based indices of photos supporting this finding."
    )
    estimated_measurements: list[MeasurementEstimate]


class LLMPhotoNote(BaseModel):
    index: int = Field(description="1-based photo index.")
    relevant: bool = Field(description="Whether the photo shows anything relevant to this area.")
    description: str = Field(description="One-sentence description of what the photo shows.")


class LLMAreaResponse(BaseModel):
    items: list[LLMItemFinding]
    photos: list[LLMPhotoNote]
    overall_notes: str


# ---------------------------------------------------------------- Tool results
class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


class PhotoInfo(BaseModel):
    index: int
    source: str = Field(description="Photo reference with query string removed.")
    ok: bool
    error: str | None = None
    original_width: int | None = None
    original_height: int | None = None
    original_format: str | None = None
    sent_width: int | None = None
    sent_height: int | None = None
    sent_bytes: int | None = None
    relevant: bool | None = None
    description: str | None = None


class ItemResult(BaseModel):
    item_id: str
    title: str
    level: LevelName
    status: Status
    confidence: float
    decision: Decision
    review_reasons: list[str] = Field(default_factory=list)
    observations: str = ""
    issues: list[str] = Field(default_factory=list)
    remediation: str | None = None
    additional_info_needed: str | None = None
    evidence_photo_indices: list[int] = Field(default_factory=list)
    estimated_measurements: list[MeasurementEstimate] = Field(default_factory=list)
    photo_verifiable: Literal["yes", "partial", "no"]
    source_refs: list[str] = Field(default_factory=list)


class Thresholds(BaseModel):
    base: float
    compliant: float


class AreaAssessment(BaseModel):
    area_id: str
    area_name: str
    level: LevelName
    status: Status
    decision: Decision
    confidence: float = Field(description="Minimum item confidence (0 if no items).")
    items: list[ItemResult]
    photos: list[PhotoInfo]
    remediation_actions: list[str] = Field(default_factory=list)
    info_requests: list[str] = Field(default_factory=list)
    notes: str = ""
    thresholds: Thresholds
    provider: str | None = None
    model: str | None = None
    usage: Usage = Field(default_factory=Usage)
    latency_ms: int | None = None
    errors: list[str] = Field(default_factory=list)


class AreaSummary(BaseModel):
    area_id: str
    status: Status
    decision: Decision
    confidence: float


class PropertySummary(BaseModel):
    level: LevelName
    overall_status: Status
    designation_ready: bool = Field(
        description="True only if every required area was assessed and all items are "
        "compliant/not_applicable "
        "and auto-accepted."
    )
    decision: Decision
    areas: list[AreaSummary]
    missing_areas: list[str] = Field(description="Areas required for the level that were not assessed.")
    status_counts: dict[str, int]
    remediation_actions: list[str]
    info_requests: list[str]
    items_needing_review: list[str]
    usage: Usage = Field(default_factory=Usage)


class BatchResult(BaseModel):
    assessments: list[AreaAssessment]
    summary: PropertySummary


class EligibilityCheck(BaseModel):
    check: str
    result: Literal["pass", "fail", "case_by_case", "unknown"]
    detail: str


class EligibilityResult(BaseModel):
    eligibility: Literal["eligible", "not_eligible", "case_by_case", "needs_more_info"]
    checks: list[EligibilityCheck]
    photo_assessment: AreaAssessment | None = None
    notes: list[str] = Field(default_factory=list)
