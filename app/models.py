from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=300)
    max_results: int = Field(default=8, ge=1, le=20)


class Evidence(BaseModel):
    model_config = ConfigDict(extra="ignore")

    evidence_id: str
    url: str
    title: str | None = None
    text: str
    section: str | None = None
    kind: str = "page"


class AttributedValue(BaseModel):
    model_config = ConfigDict(extra="ignore")

    value: str | None = None
    source_url: str | None = None
    source_text: str | None = None
    source_section: str | None = None
    evidence_id: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class EntityResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    entity_id: str
    name: AttributedValue = Field(default_factory=AttributedValue)
    entity_type: str | None = None
    description: AttributedValue = Field(default_factory=AttributedValue)
    website: AttributedValue = Field(default_factory=AttributedValue)
    location: AttributedValue = Field(default_factory=AttributedValue)
    category: AttributedValue = Field(default_factory=AttributedValue)
    tags: list[str] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)

    @field_validator(
        "name",
        "description",
        "website",
        "location",
        "category",
        mode="before",
    )
    @classmethod
    def _null_attributed_value_to_empty(cls, value: Any) -> Any:
        """LLMs often emit null for missing nested objects; coerce to empty AttributedValue."""
        if value is None:
            return {}
        return value


class SearchResponse(BaseModel):
    query: str
    entity_type: str
    results: list[EntityResult]
    partial: bool = False
    timings_ms: dict[str, int] = Field(default_factory=dict)


class QueryPlan(BaseModel):
    query: str
    entity_type: str
    target_attributes: list[str]
    search_queries: list[str]
    max_results: int


class SearchHit(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str
    url: str
    snippet: str = ""
    rank: int
    query_variant: str


class PageDocument(BaseModel):
    model_config = ConfigDict(extra="ignore")

    url: str
    title: str
    clean_text: str
    fetched_at: datetime = Field(default_factory=utc_now)
    status_code: int | None = None


class FetchOutcome(BaseModel):
    documents: list[PageDocument] = Field(default_factory=list)
    attempted: int = 0
    completed: int = 0
    partial: bool = False


class ExtractionEnvelope(BaseModel):
    model_config = ConfigDict(extra="ignore")

    results: list[EntityResult] = Field(default_factory=list)


class CacheEntry(BaseModel):
    value: dict[str, Any]
    expires_at: float | None = None
