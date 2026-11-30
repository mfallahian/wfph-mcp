from .base import ProviderError, VisionProvider, VisionRequest, VisionResult

__all__ = ["ProviderError", "VisionProvider", "VisionRequest", "VisionResult", "build_provider"]


def build_provider(settings) -> VisionProvider:  # noqa: ANN001
    if settings.provider == "openai":
        from .openai_provider import OpenAIVisionProvider

        return OpenAIVisionProvider(settings)
    raise ValueError(f"unknown provider {settings.provider!r}")
