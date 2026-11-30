from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image

from wfph_mcp.config import Settings
from wfph_mcp.models import LLMAreaResponse, LLMItemFinding, LLMPhotoNote, Usage
from wfph_mcp.providers.base import VisionRequest, VisionResult


def make_jpeg(w: int = 400, h: int = 300, color=(120, 160, 90), orientation: int | None = None) -> bytes:
    img = Image.new("RGB", (w, h), color)
    buf = io.BytesIO()
    kwargs = {}
    if orientation:
        exif = Image.Exif()
        exif[0x0112] = orientation
        kwargs["exif"] = exif.tobytes()
    img.save(buf, format="JPEG", **kwargs)
    return buf.getvalue()


@pytest.fixture
def photo_dir(tmp_path: Path) -> Path:
    d = tmp_path / "photos"
    d.mkdir()
    for i in range(3):
        (d / f"p{i}.jpg").write_bytes(make_jpeg())
    return d


@pytest.fixture
def settings(photo_dir: Path) -> Settings:
    return Settings(_env_file=None, allow_local_files=True, local_files_root=photo_dir.parent)


class FakeProvider:
    """Returns a configurable finding for every requested item id."""

    name = "fake"

    def __init__(
        self,
        status: str = "compliant",
        confidence: float = 0.95,
        overrides: dict | None = None,
        omit: set[str] | None = None,
    ) -> None:
        self.status = status
        self.confidence = confidence
        self.overrides = overrides or {}
        self.omit = omit or set()
        self.requests: list[VisionRequest] = []

    async def assess(self, request: VisionRequest) -> VisionResult:
        self.requests.append(request)
        ids = (
            request.user_prompt.rsplit("Return one finding per requirement id: ", 1)[1]
            .rstrip(".")
            .split(", ")
        )
        items = []
        for item_id in ids:
            if item_id in self.omit:
                continue
            status, conf = self.overrides.get(item_id, (self.status, self.confidence))
            items.append(
                LLMItemFinding(
                    item_id=item_id,
                    status=status,
                    confidence=conf,
                    observations="obs",
                    issues=[],
                    remediation=None,
                    additional_info_needed=None,
                    evidence_photo_indices=[1, 99],
                    estimated_measurements=[],
                )
            )
        photos = [
            LLMPhotoNote(index=i + 1, relevant=True, description="d") for i in range(len(request.images))
        ]
        return VisionResult(
            response=LLMAreaResponse(items=items, photos=photos, overall_notes="ok"),
            model="fake-model",
            usage=Usage(input_tokens=10, output_tokens=5, total_tokens=15),
            latency_ms=1,
        )
