"""Area assessment orchestration: fetch -> normalize -> joint LLM call -> decisions & roll-up."""

from __future__ import annotations

import asyncio
import logging

from .config import Settings
from .fetch import FetchError, PhotoFetcher, redact
from .images import ImageError, NormalizedImage, normalize_image
from .models import (
    STATUS_SEVERITY,
    AreaAssessment,
    ItemResult,
    LLMItemFinding,
    PhotoInfo,
    Status,
    Thresholds,
)
from .prompt import build_system_prompt, build_user_prompt
from .providers.base import ProviderError, VisionProvider, VisionRequest
from .rules import Area, Catalog, Level, RuleItem

log = logging.getLogger(__name__)

ACTION_STATUSES = {"non_compliant", "needs_changes"}


def decide(
    status: str, confidence: float, item: RuleItem, base: float, compliant: float
) -> tuple[str, list[str]]:
    """Return (decision, review_reasons) for one item using asymmetric thresholds."""
    reasons: list[str] = []
    needed = compliant if status == "compliant" else base
    if confidence < needed:
        reasons.append(
            f"confidence {confidence:.2f} below {'compliant ' if status == 'compliant' else ''}"
            f"threshold {needed:.2f}"
        )
    if status == "compliant" and item.photo_verifiable == "no":
        reasons.append("requirement cannot be verified from photos alone; documentation required")
    return ("needs_human_review" if reasons else "auto_accepted"), reasons


def roll_up(statuses: list[str]) -> Status:
    """Worst status wins; all not_applicable (or empty) -> not_applicable."""
    relevant = [s for s in statuses if s != "not_applicable"]
    if not relevant:
        return "not_applicable"
    return max(relevant, key=STATUS_SEVERITY.__getitem__)  # type: ignore[return-value]


def _item_result(
    item: RuleItem, f: LLMItemFinding | None, n_photos: int, base: float, compliant: float
) -> ItemResult:
    if f is None:
        status, conf = "needs_more_info", 0.0
        data = dict(
            observations="Model returned no finding for this requirement.",
            additional_info_needed=item.evidence_needed or "Photos clearly showing this requirement.",
        )
    else:
        status, conf = f.status, min(max(float(f.confidence), 0.0), 1.0)
        remediation = f.remediation
        if status in ACTION_STATUSES and not remediation:
            remediation = item.remediation.strip()
        info = f.additional_info_needed
        if status == "needs_more_info" and not info:
            info = item.evidence_needed or "Clearer photos of this requirement."
        data = dict(
            observations=f.observations,
            issues=list(f.issues),
            remediation=remediation if status in ACTION_STATUSES else None,
            additional_info_needed=info if status == "needs_more_info" else None,
            evidence_photo_indices=sorted({i for i in f.evidence_photo_indices if 1 <= i <= n_photos}),
            estimated_measurements=list(f.estimated_measurements),
        )
    decision, reasons = decide(status, conf, item, base, compliant)
    return ItemResult(
        item_id=item.id,
        title=item.title,
        level=item.level,
        status=status,
        confidence=round(conf, 3),
        decision=decision,
        review_reasons=reasons,
        photo_verifiable=item.photo_verifiable,
        source_refs=item.source_refs,
        **data,
    )


class Assessor:
    def __init__(
        self,
        settings: Settings,
        catalog: Catalog,
        provider: VisionProvider,
        fetcher: PhotoFetcher | None = None,
    ) -> None:
        self.settings = settings
        self.catalog = catalog
        self.provider = provider
        self.fetcher = fetcher or PhotoFetcher(settings)
        self._sem = asyncio.Semaphore(settings.max_concurrency)

    def select_items(self, area: Area, level: Level, item_ids: list[str] | None) -> list[RuleItem]:
        items = area.items_for_level(level)
        if item_ids:
            wanted = set(item_ids)
            unknown = wanted - {i.id for i in area.items}
            if unknown:
                raise ValueError(f"Unknown item_ids for area {area.id}: {sorted(unknown)}")
            items = [i for i in items if i.id in wanted]
        return items

    async def _load_photo(self, idx: int, ref: str) -> tuple[PhotoInfo, NormalizedImage | None]:
        info = PhotoInfo(index=idx, source=redact(ref), ok=False)
        try:
            raw = await self.fetcher.fetch(ref)
            img = await asyncio.to_thread(
                normalize_image,
                raw,
                max_edge=self.settings.image_max_edge,
                quality=self.settings.image_jpeg_quality,
            )
        except (FetchError, ImageError) as e:
            info.error = str(e)
            return info, None
        except Exception as e:  # noqa: BLE001 - network errors etc.
            info.error = f"{type(e).__name__}: could not load photo"
            log.warning("photo %d failed: %s", idx, type(e).__name__)
            return info, None
        info.ok = True
        info.original_width, info.original_height = img.original_width, img.original_height
        info.original_format = img.original_format
        info.sent_width, info.sent_height, info.sent_bytes = img.width, img.height, len(img.data)
        return info, img

    async def assess_area(
        self,
        area_id: str,
        photo_urls: list[str],
        level: Level = "essential",
        context: str | None = None,
        item_ids: list[str] | None = None,
        confidence_threshold: float | None = None,
    ) -> AreaAssessment:
        area = self.catalog.area(area_id)
        items = self.select_items(area, level, item_ids)
        if not photo_urls:
            raise ValueError("photo_urls must contain at least one photo")
        if len(photo_urls) > self.settings.max_photos_per_call:
            raise ValueError(
                f"{len(photo_urls)} photos exceeds WFPH_MAX_PHOTOS_PER_CALL="
                f"{self.settings.max_photos_per_call}; "
                "split into multiple calls or choose the most relevant photos"
            )
        base, compliant = self.settings.thresholds(confidence_threshold)
        thresholds = Thresholds(base=base, compliant=compliant)

        loaded = await asyncio.gather(*(self._load_photo(i + 1, u) for i, u in enumerate(photo_urls)))
        photos = [p for p, _ in loaded]
        good = [(p, img) for p, img in loaded if img is not None]
        errors = [f"photo {p.index}: {p.error}" for p in photos if not p.ok]

        result = AreaAssessment(
            area_id=area.id,
            area_name=area.name,
            level=level,
            status="needs_more_info",
            decision="needs_human_review",
            confidence=0.0,
            items=[],
            photos=photos,
            thresholds=thresholds,
            provider=self.provider.name,
            errors=errors,
        )

        findings: dict[str, LLMItemFinding] = {}
        n_sent = len(good)
        if not items:
            result.status, result.decision = "not_applicable", "auto_accepted"
            result.notes = "No requirements apply to this area at the requested level."
            return result
        if not good:
            result.notes = "No photos could be loaded; nothing was sent to the vision model."
        else:
            # Re-number the successfully loaded photos 1..n for the model; map back afterwards.
            sent_to_orig = {k + 1: p.index for k, (p, _) in enumerate(good)}
            req = VisionRequest(
                system_prompt=build_system_prompt(self.catalog),
                user_prompt=build_user_prompt(area, items, level, n_sent, context),
                images=[img for _, img in good],
                image_labels=[f"Photo {k + 1}" for k in range(n_sent)],
            )
            try:
                async with self._sem:
                    vr = await self.provider.assess(req)
            except ProviderError as e:
                result.errors.append(str(e))
                result.notes = "Vision provider failed; all items need human review."
            else:
                result.model, result.usage, result.latency_ms = vr.model, vr.usage, vr.latency_ms
                result.notes = vr.response.overall_notes
                valid = {i.id for i in items}
                for f in vr.response.items:
                    if f.item_id in valid and f.item_id not in findings:
                        f.evidence_photo_indices = [
                            sent_to_orig[i] for i in f.evidence_photo_indices if i in sent_to_orig
                        ]
                        findings[f.item_id] = f
                by_orig = {p.index: p for p in photos}
                for note in vr.response.photos:
                    p = by_orig.get(sent_to_orig.get(note.index, -1))
                    if p is not None:
                        p.relevant, p.description = note.relevant, note.description

        n_total = len(photo_urls)
        result.items = [_item_result(i, findings.get(i.id), n_total, base, compliant) for i in items]
        result.status = roll_up([r.status for r in result.items])
        needs_review = any(r.decision == "needs_human_review" for r in result.items)
        result.decision = "needs_human_review" if needs_review else "auto_accepted"
        result.confidence = round(min((r.confidence for r in result.items), default=0.0), 3)
        result.remediation_actions = [
            f"{r.item_id}: {r.remediation}"
            for r in result.items
            if r.status in ACTION_STATUSES and r.remediation
        ]
        result.info_requests = [
            f"{r.item_id}: {r.additional_info_needed}"
            for r in result.items
            if r.status == "needs_more_info" and r.additional_info_needed
        ]
        return result
