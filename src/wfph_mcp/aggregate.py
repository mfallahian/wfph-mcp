"""Deterministic property roll-up and eligibility checks."""

from __future__ import annotations

from .models import (
    STATUS_SEVERITY,
    AreaAssessment,
    AreaSummary,
    EligibilityCheck,
    PropertySummary,
    Usage,
)
from .rules import Catalog, Level

OK_STATUSES = {"compliant", "not_applicable"}


def summarize_property(assessments: list[AreaAssessment], level: Level, catalog: Catalog) -> PropertySummary:
    """Combine area assessments into a property-level summary (no LLM involved).

    If an area was assessed more than once, the latest assessment (last in the list) wins.
    """
    latest: dict[str, AreaAssessment] = {}
    for a in assessments:
        latest[a.area_id] = a
    required = [a.id for a in catalog.areas_for_level(level)]
    missing = [a for a in required if a not in latest]

    counts: dict[str, int] = dict.fromkeys(STATUS_SEVERITY, 0)
    remediation, info, review = [], [], []
    usage = Usage()
    for a in latest.values():
        usage.input_tokens += a.usage.input_tokens
        usage.output_tokens += a.usage.output_tokens
        usage.total_tokens += a.usage.total_tokens
        for r in a.items:
            counts[r.status] = counts.get(r.status, 0) + 1
            if r.remediation and r.status in ("non_compliant", "needs_changes"):
                remediation.append(f"[{a.area_id}/{r.item_id}] {r.remediation}")
            if r.additional_info_needed and r.status == "needs_more_info":
                info.append(f"[{a.area_id}/{r.item_id}] {r.additional_info_needed}")
            if r.decision == "needs_human_review":
                review.append(f"{a.area_id}/{r.item_id}")
        if a.errors and not a.items:
            review.append(f"{a.area_id}: " + "; ".join(a.errors))

    relevant = [a.status for a in latest.values() if a.status != "not_applicable"]
    overall = max(relevant, key=STATUS_SEVERITY.__getitem__) if relevant else "not_applicable"
    if missing and STATUS_SEVERITY[overall] < STATUS_SEVERITY["needs_more_info"]:
        overall = "needs_more_info"
        info.append("Assess missing areas: " + ", ".join(missing))

    all_ok = all(r.status in OK_STATUSES for a in latest.values() for r in a.items)
    any_review = bool(review) or any(a.decision == "needs_human_review" for a in latest.values())
    return PropertySummary(
        level=level,
        overall_status=overall,
        designation_ready=bool(latest) and not missing and all_ok and not any_review,
        decision="needs_human_review" if any_review else "auto_accepted",
        areas=[
            AreaSummary(area_id=a.area_id, status=a.status, decision=a.decision, confidence=a.confidence)
            for a in latest.values()
        ],
        missing_areas=missing,
        status_counts={k: v for k, v in counts.items() if v},
        remediation_actions=remediation,
        info_requests=info,
        items_needing_review=review,
        usage=usage,
    )


# ------------------------------------------------------------------ eligibility (TS 1.1.3)
ELIGIBLE_TYPES = {"single_family_detached", "modular"}
CASE_BY_CASE_TYPES = {"attached_unit"}  # townhome/duplex/triplex, no managing entity
INELIGIBLE_TYPES = {
    "condominium": "Condominiums are covered by the Wildfire Prepared Multifamily standard, not Home.",
    "multifamily_rental": "Rental apartments are covered by the Multifamily standard.",
    "mobile_home": "Mobile homes built before June 15, 1976 are not eligible.",
    "commercial": "Commercial and nonresidential buildings are not eligible.",
    "mixed_use": "Mixed-use (commercial/residential) buildings are not eligible.",
}
DWELLING_TYPES = sorted(ELIGIBLE_TYPES | CASE_BY_CASE_TYPES | set(INELIGIBLE_TYPES) | {"manufactured"})


def eligibility_checks(
    *,
    state: str | None,
    program_states: list[str],
    dwelling_type: str | None,
    stories_above_grade: int | None,
    year_built: int | None,
    has_managing_entity: bool | None,
    all_owners_participate: bool | None,
    under_construction: bool | None,
) -> list[EligibilityCheck]:
    checks: list[EligibilityCheck] = []

    if state is None:
        checks.append(EligibilityCheck(check="state", result="unknown", detail="State not provided."))
    elif state.strip().upper() in program_states:
        checks.append(
            EligibilityCheck(
                check="state", result="pass", detail=f"{state.upper()} is in the configured program states."
            )
        )
    else:
        checks.append(
            EligibilityCheck(
                check="state",
                result="fail",
                detail=f"{state.upper()} is not in configured program states ({', '.join(program_states)}); "
                "verify current availability at wildfireprepared.org.",
            )
        )

    dt = (dwelling_type or "").strip().lower() or None
    if dt is None:
        checks.append(
            EligibilityCheck(check="dwelling_type", result="unknown", detail="Dwelling type not provided.")
        )
    elif dt in ELIGIBLE_TYPES:
        checks.append(
            EligibilityCheck(check="dwelling_type", result="pass", detail=f"{dt} is a qualifying type.")
        )
    elif dt == "manufactured":
        if year_built is None:
            checks.append(
                EligibilityCheck(
                    check="dwelling_type",
                    result="unknown",
                    detail="HUD-code manufactured homes must be built after July 1994; "
                    "year_built is required.",
                )
            )
        elif year_built >= 1995:
            checks.append(
                EligibilityCheck(
                    check="dwelling_type",
                    result="pass",
                    detail=f"Manufactured home built {year_built} (after July 1994).",
                )
            )
        elif year_built == 1994:
            checks.append(
                EligibilityCheck(
                    check="dwelling_type",
                    result="unknown",
                    detail="Built in 1994: must be after July 1994; confirm build date "
                    "from the HUD data plate.",
                )
            )
        else:
            checks.append(
                EligibilityCheck(
                    check="dwelling_type",
                    result="fail",
                    detail=f"Manufactured home built {year_built} (on/before July 1994).",
                )
            )
    elif dt in CASE_BY_CASE_TYPES:
        if has_managing_entity:
            checks.append(
                EligibilityCheck(
                    check="dwelling_type",
                    result="fail",
                    detail="Attached units with a managing entity (HOA/condo association "
                    "controlling exteriors) fall under the Multifamily standard.",
                )
            )
        elif all_owners_participate is False:
            checks.append(
                EligibilityCheck(
                    check="dwelling_type",
                    result="fail",
                    detail="All unit owners must participate; individual units are not "
                    "eligible unless the entire building is designated.",
                )
            )
        else:
            checks.append(
                EligibilityCheck(
                    check="dwelling_type",
                    result="case_by_case",
                    detail="Owner-occupied attached units (up to 3) without a managing "
                    "entity are reviewed case-by-case; whole building must participate.",
                )
            )
    elif dt in INELIGIBLE_TYPES:
        checks.append(EligibilityCheck(check="dwelling_type", result="fail", detail=INELIGIBLE_TYPES[dt]))
    else:
        checks.append(
            EligibilityCheck(
                check="dwelling_type",
                result="unknown",
                detail=f"Unrecognized dwelling type {dt!r}. Use one of: " + ", ".join(DWELLING_TYPES),
            )
        )

    if stories_above_grade is None:
        checks.append(
            EligibilityCheck(check="stories", result="unknown", detail="Stories above grade not provided.")
        )
    elif stories_above_grade <= 3:
        checks.append(
            EligibilityCheck(
                check="stories", result="pass", detail=f"{stories_above_grade} stories above grade (limit 3)."
            )
        )
    else:
        checks.append(
            EligibilityCheck(
                check="stories",
                result="case_by_case",
                detail=f"{stories_above_grade} stories exceeds 3; case-by-case review.",
            )
        )

    if under_construction is None:
        checks.append(
            EligibilityCheck(
                check="construction", result="unknown", detail="Construction status not provided."
            )
        )
    elif under_construction:
        checks.append(
            EligibilityCheck(
                check="construction",
                result="fail",
                detail="Properties under active construction are not eligible.",
            )
        )
    else:
        checks.append(
            EligibilityCheck(check="construction", result="pass", detail="Not under active construction.")
        )
    return checks


def overall_eligibility(results: list[str]) -> str:
    if "fail" in results:
        return "not_eligible"
    if "unknown" in results:
        return "needs_more_info"
    if "case_by_case" in results:
        return "case_by_case"
    return "eligible"
