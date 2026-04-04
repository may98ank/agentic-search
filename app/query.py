from __future__ import annotations

import re

from app.logging import get_logger
from app.models import QueryPlan

logger = get_logger("query")


class QueryPlanner:
    def plan(self, query: str, max_results: int) -> QueryPlan:
        normalized = self._normalize(query)
        entity_type = self._infer_entity_type(normalized)
        target_attributes = self._target_attributes(entity_type)
        search_queries = self._search_queries(query, entity_type)
        plan = QueryPlan(
            query=query,
            entity_type=entity_type,
            target_attributes=target_attributes,
            search_queries=search_queries,
            max_results=max_results,
        )
        logger.info("Query plan entity_type=%r", entity_type)
        return plan

    def _query_has_keyword(self, query: str, keyword: str) -> bool:
        # whole-word match for short tokens — stops "ai" matching inside "fair", etc.
        if " " in keyword:
            return keyword in query
        if len(keyword) <= 3:
            return bool(re.search(rf"\b{re.escape(keyword)}\b", query))
        return keyword in query

    def _infer_entity_type(self, query: str) -> str:
        restaurant_keywords = (
            "pizza",
            "restaurant",
            "restaurants",
            "cafe",
            "cafes",
            "coffee",
            "burger",
            "food",
            "brunch",
        )
        software_keywords = (
            "open source",
            "database",
            "tool",
            "tools",
            "library",
            "libraries",
            "framework",
            "sdk",
            "github",
        )
        company_keywords = (
            "startup",
            "startups",
            "company",
            "companies",
            "vendor",
            "vendors",
            "platform",
            "platforms",
            "ai",
        )

        if any(self._query_has_keyword(query, keyword) for keyword in restaurant_keywords):
            return "restaurant"
        if any(self._query_has_keyword(query, keyword) for keyword in software_keywords):
            return "software"
        if any(self._query_has_keyword(query, keyword) for keyword in company_keywords):
            return "company"
        return "entity"

    def _target_attributes(self, entity_type: str) -> list[str]:
        shared = ["name", "description", "website", "category"]
        if entity_type == "restaurant":
            return shared + ["location", "cuisine", "price_level"]
        if entity_type == "software":
            return shared + ["license", "github_url", "language"]
        if entity_type == "company":
            return shared + ["location", "market", "funding_stage"]
        return shared + ["location"]

    def _search_queries(self, raw_query: str, entity_type: str) -> list[str]:
        queries = [raw_query.strip()]
        lowered = raw_query.lower()

        candidates: list[str] = []
        if entity_type == "restaurant" and "best" not in lowered:
            candidates.append(f"best {raw_query}")
        elif entity_type == "software" and "github" not in lowered:
            candidates.append(f"{raw_query} github")
        elif entity_type == "company" and "companies" not in lowered:
            candidates.append(f"{raw_query} companies")

        if "list" not in lowered and entity_type != "restaurant":
            candidates.append(f"{raw_query} list")

        for candidate in candidates:
            cleaned = candidate.strip()
            if cleaned and cleaned not in queries:
                queries.append(cleaned)
            if len(queries) == 3:
                break
        return queries

    def _normalize(self, query: str) -> str:
        query = query.lower().strip()
        return re.sub(r"\s+", " ", query)
