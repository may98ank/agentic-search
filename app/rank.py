from __future__ import annotations

import re
from urllib.parse import urlparse

from app.models import AttributedValue, EntityResult, Evidence


class EntityRanker:
    def rank(
        self,
        entities: list[EntityResult],
        *,
        limit: int,
    ) -> list[EntityResult]:
        merged = self._merge_entities(entities)
        ranked = sorted(
            merged,
            key=lambda entity: (
                self._score(entity),
                len(entity.evidence),
                entity.name.value or "",
            ),
            reverse=True,
        )
        return ranked[:limit]

    def _merge_entities(self, entities: list[EntityResult]) -> list[EntityResult]:
        merged: dict[str, EntityResult] = {}
        for entity in entities:
            key = self._entity_key(entity)
            if key not in merged:
                merged[key] = entity.model_copy(deep=True)
                continue
            current = merged[key]
            current.evidence = self._merge_evidence(current.evidence, entity.evidence)
            current.tags = sorted(set(current.tags + entity.tags))
            current.name = self._choose_value(current.name, entity.name)
            current.description = self._choose_value(current.description, entity.description)
            current.website = self._choose_value(current.website, entity.website)
            current.location = self._choose_value(current.location, entity.location)
            current.category = self._choose_value(current.category, entity.category)
            current.confidence = max(current.confidence, entity.confidence)
        return list(merged.values())

    def _entity_key(self, entity: EntityResult) -> str:
        website = entity.website.value or ""
        domain = self._domain(website)
        if domain:
            return f"domain:{domain}"
        name = entity.name.value or entity.entity_id
        return f"name:{self._slugify(name)}"

    def _score(self, entity: EntityResult) -> float:
        score = entity.confidence
        if entity.website.value:
            score += 0.15
        if entity.description.value:
            score += 0.1
        if entity.category.value:
            score += 0.05
        score += min(len(entity.evidence) * 0.05, 0.2)
        return score

    def _choose_value(
        self,
        left: AttributedValue,
        right: AttributedValue,
    ) -> AttributedValue:
        if not left.value:
            return right
        if not right.value:
            return left
        left_score = self._attributed_score(left)
        right_score = self._attributed_score(right)
        return right if right_score > left_score else left

    def _attributed_score(self, value: AttributedValue) -> float:
        score = value.confidence or 0.0
        if value.source_url and value.value:
            score += 0.2
        if value.source_text:
            score += 0.1
        return score

    def _merge_evidence(
        self,
        left: list[Evidence],
        right: list[Evidence],
    ) -> list[Evidence]:
        merged = {item.evidence_id: item for item in left}
        for item in right:
            merged.setdefault(item.evidence_id, item)
        return list(merged.values())

    def _domain(self, url: str) -> str:
        parsed = urlparse(url)
        netloc = parsed.netloc.lower().replace("www.", "")
        return netloc

    def _slugify(self, value: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
