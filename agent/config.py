"""Runtime configuration for live vs fixture modes."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = ROOT / ".data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DRA_", env_file=".env", extra="ignore")

    mode: str = Field(default="fixture", description="fixture | live")
    data_dir: Path = Field(default=DEFAULT_DATA_DIR)

    restate_ingress: str = "http://127.0.0.1:8080"
    restate_admin: str = "http://127.0.0.1:9070"
    worker_url: str = "http://127.0.0.1:9080"
    gateway_host: str = "127.0.0.1"
    gateway_port: int = 8000

    searxng_url: str = "http://127.0.0.1:8100"
    crawl_url: str = "http://127.0.0.1:8101"

    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    max_sources: int = 3

    @property
    def outbox_path(self) -> Path:
        return self.data_dir / "outbox.sqlite3"

    @property
    def synthesis_mode(self) -> str:
        if self.openai_api_key:
            return "live_llm"
        return "deterministic_fallback"

    @property
    def is_fixture(self) -> bool:
        return self.mode.lower() == "fixture"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    # Allow classic OPENAI_API_KEY without DRA_ prefix.
    if not settings.openai_api_key:
        settings.openai_api_key = os.environ.get("OPENAI_API_KEY")
    return settings
