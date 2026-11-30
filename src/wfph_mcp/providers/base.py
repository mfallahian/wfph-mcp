"""Vision provider interface."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from ..images import NormalizedImage
from ..models import LLMAreaResponse, Usage


@dataclass
class VisionRequest:
    system_prompt: str
    user_prompt: str
    images: list[NormalizedImage]
    image_labels: list[str] = field(default_factory=list)


@dataclass
class VisionResult:
    response: LLMAreaResponse
    model: str
    usage: Usage
    latency_ms: int


@runtime_checkable
class VisionProvider(Protocol):
    name: str

    async def assess(self, request: VisionRequest) -> VisionResult: ...


class ProviderError(RuntimeError):
    """Raised when the vision backend fails or returns unusable output."""
