"""Runtime configuration (environment variables prefixed with ``WFPH_``)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

DEFAULT_PROGRAM_STATES = [
    "AZ",
    "CA",
    "CO",
    "FL",
    "ID",
    "MT",
    "NV",
    "NM",
    "OK",
    "OR",
    "TX",
    "UT",
    "WA",
    "WY",
]


def _split_csv(value: object) -> object:
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WFPH_", env_file=".env", extra="ignore")

    # Vision provider
    provider: Literal["openai"] = "openai"
    openai_model: str = "gpt-5-mini"
    openai_base_url: str | None = None
    openai_reasoning_effort: Literal["minimal", "low", "medium", "high"] | None = "low"
    openai_timeout_s: float = 180.0
    openai_max_retries: int = 2

    # Image normalization
    image_max_edge: int = Field(1600, ge=256, le=4096)
    image_jpeg_quality: int = Field(85, ge=30, le=100)
    image_detail: Literal["low", "high", "auto"] = "high"
    max_photos_per_call: int = Field(12, ge=1, le=50)

    # Fetching
    max_image_bytes: int = 30 * 1024 * 1024
    fetch_timeout_s: float = 20.0
    max_redirects: int = 3
    allowed_hosts: Annotated[list[str], NoDecode] = Field(default_factory=list)
    allow_http: bool = False
    allow_local_files: bool = False
    local_files_root: Path | None = None

    # Decisions
    confidence_threshold: float = Field(0.70, ge=0.0, le=1.0)
    compliant_threshold: float = Field(0.85, ge=0.0, le=1.0)

    # Misc
    max_concurrency: int = Field(3, ge=1, le=32)
    program_states: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: list(DEFAULT_PROGRAM_STATES)
    )
    log_level: str = "INFO"
    http_host: str = "127.0.0.1"
    http_port: int = 8000
    http_bearer_token: SecretStr | None = Field(default=None, repr=False)

    @field_validator("allowed_hosts", "program_states", mode="before")
    @classmethod
    def _csv(cls, v: object) -> object:
        return _split_csv(v)

    @field_validator("program_states")
    @classmethod
    def _upper(cls, v: list[str]) -> list[str]:
        return [s.upper() for s in v]

    @field_validator("allowed_hosts")
    @classmethod
    def _lower(cls, v: list[str]) -> list[str]:
        return [s.lower() for s in v]

    @model_validator(mode="after")
    def _check(self) -> Settings:
        if self.compliant_threshold < self.confidence_threshold:
            raise ValueError("WFPH_COMPLIANT_THRESHOLD must be >= WFPH_CONFIDENCE_THRESHOLD")
        if self.allow_local_files and self.local_files_root is None:
            raise ValueError("WFPH_LOCAL_FILES_ROOT is required when WFPH_ALLOW_LOCAL_FILES=true")
        return self

    def thresholds(self, override: float | None = None) -> tuple[float, float]:
        """Return (base, compliant) thresholds; ``override`` shifts both, keeping the compliant margin."""
        if override is None:
            return self.confidence_threshold, self.compliant_threshold
        margin = self.compliant_threshold - self.confidence_threshold
        base = min(max(override, 0.0), 1.0)
        return base, max(base, min(0.99, base + margin))


@lru_cache
def get_settings() -> Settings:
    return Settings()
