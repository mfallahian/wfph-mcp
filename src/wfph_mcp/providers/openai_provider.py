"""OpenAI Responses API vision provider with strict structured outputs."""

from __future__ import annotations

import time
from typing import Any

from ..config import Settings
from ..models import LLMAreaResponse, Usage
from .base import ProviderError, VisionRequest, VisionResult


class OpenAIVisionProvider:
    name = "openai"

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        self.settings = settings
        if client is None:
            from openai import AsyncOpenAI

            # API key is read from OPENAI_API_KEY by the SDK; never logged.
            client = AsyncOpenAI(
                base_url=settings.openai_base_url,
                timeout=settings.openai_timeout_s,
                max_retries=settings.openai_max_retries,
            )
        self.client = client

    def _build_input(self, request: VisionRequest) -> list[dict[str, Any]]:
        content: list[dict[str, Any]] = [{"type": "input_text", "text": request.user_prompt}]
        for i, img in enumerate(request.images):
            label = request.image_labels[i] if i < len(request.image_labels) else f"Photo {i + 1}"
            content.append({"type": "input_text", "text": label})
            content.append(
                {"type": "input_image", "image_url": img.data_url, "detail": self.settings.image_detail}
            )
        return [
            {"role": "system", "content": request.system_prompt},
            {"role": "user", "content": content},
        ]

    async def assess(self, request: VisionRequest) -> VisionResult:
        s = self.settings
        kwargs: dict[str, Any] = {
            "model": s.openai_model,
            "input": self._build_input(request),
            "text_format": LLMAreaResponse,
            "store": False,
        }
        if s.openai_reasoning_effort:
            kwargs["reasoning"] = {"effort": s.openai_reasoning_effort}
        start = time.perf_counter()
        try:
            resp = await self.client.responses.parse(**kwargs)
        except Exception as e:  # noqa: BLE001 - surface a sanitized error
            raise ProviderError(f"OpenAI request failed: {type(e).__name__}: {_safe_msg(e)}") from e
        latency_ms = int((time.perf_counter() - start) * 1000)

        parsed = getattr(resp, "output_parsed", None)
        if parsed is None:
            raise ProviderError(
                "OpenAI returned no parsed structured output (refusal or incomplete response)"
            )
        u = getattr(resp, "usage", None)
        usage = Usage(
            input_tokens=getattr(u, "input_tokens", 0) or 0,
            output_tokens=getattr(u, "output_tokens", 0) or 0,
            total_tokens=getattr(u, "total_tokens", 0) or 0,
        )
        return VisionResult(
            response=parsed, model=getattr(resp, "model", s.openai_model), usage=usage, latency_ms=latency_ms
        )


def _safe_msg(e: Exception) -> str:
    msg = str(e)
    # Defensive: never echo anything that looks like a key.
    if "sk-" in msg:
        msg = "(message redacted)"
    return msg[:500]
