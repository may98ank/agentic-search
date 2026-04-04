from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "CIIR topic entities"
    app_version: str = "0.1.0"

    serpapi_api_key: str | None = None
    serpapi_base_url: str = "https://serpapi.com/search.json"

    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model_extract: str = "gpt-4.1-mini"

    gemini_api_key: str | None = None
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_model_extract: str = "gemini-2.5-flash"

    cache_path: Path = Path(".cache/agentic_search.sqlite3")
    top_k_urls: int = Field(default=6, ge=1, le=12)
    search_timeout_ms: int = Field(default=4500, ge=500, le=10000)
    search_retry_count: int = Field(default=1, ge=0, le=3)
    fetch_concurrency: int = Field(default=5, ge=1, le=12)
    fetch_timeout_ms: int = Field(default=3500, ge=500, le=30000)
    request_deadline_ms: int = Field(
        default=25_000,
        ge=1000,
        le=120_000,
        description="Overall budget for search+fetch+extract; fetch uses roughly (deadline - 1s) as wait_for cap.",
    )
    query_cache_ttl_seconds: int = Field(default=1800, ge=0)
    page_cache_ttl_seconds: int = Field(default=43200, ge=0)
    llm_timeout_ms: int = Field(
        default=60_000,
        ge=1000,
        le=180_000,
        description="Per-LLM-request read timeout; parallel chunks each need a full window.",
    )
    llm_max_output_tokens: int = Field(default=8192, ge=512, le=32000)
    llm_extract_parallelism: int = Field(
        default=2,
        ge=1,
        le=12,
        description="Concurrent LLM extraction calls (one per search/page pair). Lower reduces timeouts; use 1 for one batched call.",
    )
    page_text_char_limit: int = Field(default=3000, ge=500, le=12000)
    evidence_text_char_limit: int = Field(default=1200, ge=200, le=4000)

    def selected_llm_provider(self) -> str | None:
        if self.openai_api_key:
            return "openai"
        if self.gemini_api_key:
            return "gemini"
        return None

    @property
    def effective_openai_base_url(self) -> str:
        return self.openai_base_url

    @property
    def effective_openai_model_extract(self) -> str:
        return self.openai_model_extract

    @property
    def effective_gemini_model_extract(self) -> str:
        return self.gemini_model_extract


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.cache_path.parent.mkdir(parents=True, exist_ok=True)
    return settings
