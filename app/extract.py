from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Protocol
from urllib.parse import urlparse

import httpx

from app.config import Settings
from app.llm import StructuredLLM, build_llm_client
from app.logging import get_logger
from app.models import AttributedValue, EntityResult, Evidence, ExtractionEnvelope, QueryPlan

logger = get_logger("extract")


class ExtractionError(RuntimeError):
    pass


class Extractor(Protocol):
    async def extract(
        self,
        plan: QueryPlan,
        evidences: list[Evidence],
    ) -> list[EntityResult]:
        ...


class HeuristicExtractor:
    """Heuristic fallback when no LLM is configured or the model request fails. Filters obvious listicle-style titles."""

    # First label of registrable domain — poor stand-ins for a company name on directory sites.
    _BAD_DOMAIN_LABELS = frozenset(
        {
            "ycombinator",
            "medium",
            "wikipedia",
            "reddit",
            "google",
            "github",
            "medicalfuturist",
            "openloophealth",
            "solutelabs",
        }
    )

    async def extract(
        self,
        plan: QueryPlan,
        evidences: list[Evidence],
    ) -> list[EntityResult]:
        entities: dict[str, EntityResult] = {}
        for evidence in evidences:
            name = self._derive_name(evidence)
            if not name:
                continue
            key = self._normalize_key(name)
            if key in entities:
                entities[key].evidence.append(evidence)
                continue
            website = self._base_website(evidence.url)
            summary_text = evidence.text[:220]
            entity = EntityResult(
                entity_id=key,
                name=AttributedValue(
                    value=name,
                    source_url=evidence.url,
                    source_text=evidence.title or summary_text,
                    source_section=evidence.section,
                    evidence_id=evidence.evidence_id,
                    confidence=0.45,
                ),
                entity_type=plan.entity_type,
                description=AttributedValue(
                    value=summary_text,
                    source_url=evidence.url,
                    source_text=summary_text,
                    source_section=evidence.section,
                    evidence_id=evidence.evidence_id,
                    confidence=0.35,
                ),
                website=AttributedValue(
                    value=website,
                    source_url=evidence.url,
                    source_text=evidence.url,
                    source_section=evidence.section,
                    evidence_id=evidence.evidence_id,
                    confidence=0.5,
                ),
                category=AttributedValue(
                    value=plan.entity_type,
                    source_url=evidence.url,
                    source_text=evidence.title or summary_text,
                    source_section=evidence.section,
                    evidence_id=evidence.evidence_id,
                    confidence=0.3,
                ),
                evidence=[evidence],
                confidence=0.35,
            )
            entities[key] = entity
        out = list(entities.values())
        logger.info(
            "HeuristicExtractor entities=%s query=%r",
            len(out),
            plan.query,
        )
        return out

    def _is_bad_entity_label(self, s: str) -> bool:
        """True if the string looks like an article headline or directory page, not a company/product name."""
        t = s.strip()
        if len(t) < 2 or len(t) > 72:
            return True
        words = t.split()
        if len(words) > 12:
            return True
        low = t.lower()
        if re.search(
            r"(^the\s+top\s+\d+|^top\s+\d+\s+|^best\s+|look\s+out\s+for|"
            r"and\s+why\s*$|startups\s+funded\s+by|funded\s+by\s+y\s+combinator|"
            r"companies\s+in\s+healthcare|healthcare\s+ai\s+companies|"
            r"healthcare\s+it\s+startups|artificial\s+intelligence\s+companies)",
            low,
        ):
            return True
        if low.startswith("the ") and "companies" in low and len(words) >= 6:
            return True
        return False

    def _snippet_name_hint(self, text: str) -> str | None:
        """Prefer a short leading fragment before list markers; avoid full listicle sentences."""
        if not text:
            return None
        head = re.split(r"[·•]", text, 1)[0].strip()
        head = head.split(".")[0].strip()
        if len(head) > 100:
            head = head[:100].rsplit(" ", 1)[0]
        # "1) Name" or "1. Name"
        head = re.sub(r"^\d+[\).]\s*", "", head)
        if 2 <= len(head) <= 80 and not self._is_bad_entity_label(head):
            return head
        # Two-token proper names: "Hippocratic AI", "PathAI"
        m = re.search(
            r"\b([A-Z][a-z]+(?:\.ai|\.io)?(?:\s+[A-Z][a-z]+(?:\.ai|\.io)?){0,2})\b",
            text[:400],
        )
        if m:
            cand = m.group(1).strip()
            if 2 <= len(cand) <= 60 and not self._is_bad_entity_label(cand):
                return cand
        return None

    def _derive_name(self, evidence: Evidence) -> str | None:
        candidates: list[str] = []
        if evidence.title:
            for part in re.split(r"\s[\-|:|]\s| \| ", evidence.title):
                part = part.strip()
                if part:
                    candidates.append(part)
        if evidence.text:
            hint = self._snippet_name_hint(evidence.text)
            if hint:
                candidates.append(hint)

        for raw in candidates:
            cleaned = raw.strip(" -|:,")
            if not (2 <= len(cleaned) <= 80):
                continue
            if self._is_bad_entity_label(cleaned):
                continue
            return cleaned

        netloc = urlparse(evidence.url).netloc.replace("www.", "").split(".")[0].lower()
        if netloc in self._BAD_DOMAIN_LABELS:
            return None
        if 3 <= len(netloc) <= 40 and re.match(r"^[a-z0-9-]+$", netloc):
            # Only use domain label when it plausibly names a product (e.g. hippocraticai).
            if self._is_bad_entity_label(netloc):
                return None
            return netloc
        return None

    def _base_website(self, url: str) -> str:
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            return url
        return f"{parsed.scheme}://{parsed.netloc}"

    def _normalize_key(self, value: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


_LLM_SYSTEM_PROMPT = """You extract entities from web search evidence. Return a single JSON object that matches the schema — no markdown fences, no extra commentary.

Multi-entity coverage:
- When the user asks for companies, startups, products, or similar, and the evidence lists **many names** (numbered lists, bullet lists, comma-separated names, \"top N\" articles), output **one result row per distinct named entity**, up to the requested cap in the user message.
- Do **not** return a single row for a whole article title if the body lists multiple companies—extract each company named in the text.
- It is acceptable to skip a search hit that is only a generic listicle title with no extractable names in the snippet if other evidence has clearer names.

Grounding rules:
- Only extract people, companies, products, places, or other real-world entities that are **named** in the evidence text or titles.
- Do not treat navigational pages, aggregators, or search-result chrome as entities (e.g. generic portal titles) unless the query is explicitly about that site.
- For every non-null AttributedValue field, set evidence_id and source_url to the evidence item you used, and set source_text to a short verbatim quote from that item's text or title (max ~240 characters).
- If the evidence does not support a field, use null; never invent URLs, addresses, funding, or metrics.
- Set entity_type on each result to the \"Expected entity type\" from the user message when it fits; use null only if the evidence clearly concerns a different kind of entity.
- entity_id must be a stable slug: lowercase letters, digits, and hyphens only, derived from the primary name.

Evidence traceability (required):
- Every row MUST have a non-empty `evidence` array: include the **full** Evidence object(s) copied from the evidence bundle for each evidence_id you cite in AttributedValue fields (same evidence_id, url, title, text, section, kind).
- Do not omit `evidence` or leave it empty when any field on the row is filled.

confidence is your subjective 0–1 certainty that the row is well supported by the cited evidence.

Return {"results": [...]} with one object per distinct entity."""

_EVIDENCE_PAIR_INDEX = re.compile(r"^(?:search|page)-(\d+)$")


def chunk_evidences_by_source_index(evidences: list[Evidence]) -> list[list[Evidence]]:
    # search-i and page-i pairs are grouped for parallel LLM calls
    buckets: dict[int, list[Evidence]] = {}
    for ev in evidences:
        match = _EVIDENCE_PAIR_INDEX.match(ev.evidence_id)
        if not match:
            continue
        idx = int(match.group(1))
        buckets.setdefault(idx, []).append(ev)
    chunks: list[list[Evidence]] = []
    for idx in sorted(buckets.keys()):
        chunk = buckets[idx]
        chunk.sort(key=lambda e: (0 if e.kind == "search" else 1, e.evidence_id))
        chunks.append(chunk)
    return chunks


def _normalize_entity_evidence(results: list[EntityResult], bundle: list[Evidence]) -> None:
    """Ensure each row lists Evidence from the bundle; repair empty arrays from cited evidence_ids."""
    by_id = {e.evidence_id: e for e in bundle}

    for entity in results:
        seen: set[str] = set()
        merged: list[Evidence] = []

        for ev in entity.evidence:
            key = ev.evidence_id
            if key in seen:
                continue
            seen.add(key)
            merged.append(by_id.get(key, ev))

        if not merged:
            cited: set[str] = set()
            for av in (
                entity.name,
                entity.description,
                entity.website,
                entity.location,
                entity.category,
            ):
                if av.evidence_id:
                    cited.add(av.evidence_id)
            for eid in sorted(cited):
                if eid in by_id:
                    merged.append(by_id[eid])

        if not merged:
            for av in (entity.name, entity.description, entity.website):
                if not av or not av.source_url:
                    continue
                target = av.source_url.rstrip("/")
                for ev in bundle:
                    if ev.url.rstrip("/") == target:
                        merged.append(ev)
                        break
                if merged:
                    break

        if not merged and entity.name.value:
            needle = entity.name.value.strip().lower()
            for ev in bundle:
                blob = f"{ev.title or ''} {ev.text}".lower()
                if needle in blob:
                    merged.append(ev)
                    break

        entity.evidence = merged


# Strip C0 controls (except tab/newline) that often appear when bullets decode wrong (e.g. \\x19).
_TEXT_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _sanitize_text(value: str | None) -> str | None:
    if not value:
        return None
    s = value.replace("\x19", " · ").replace("\u200b", "").replace("\ufeff", "")
    s = _TEXT_CTRL.sub("", s)
    return s if s else None


def _polish_attributed(av: AttributedValue) -> None:
    av.value = _sanitize_text(av.value)
    av.source_url = _sanitize_text(av.source_url)
    av.source_text = _sanitize_text(av.source_text)
    av.source_section = _sanitize_text(av.source_section)


def _polish_evidence_item(ev: Evidence) -> None:
    ev.title = _sanitize_text(ev.title)
    ev.text = _sanitize_text(ev.text) or ""
    if ev.section is not None:
        ev.section = _sanitize_text(ev.section)


def _polish_extraction_results(results: list[EntityResult], plan: QueryPlan) -> None:
    """Backfill plan defaults and clean noisy characters from model output."""
    for entity in results:
        if entity.entity_type is None:
            entity.entity_type = plan.entity_type
        for av in (
            entity.name,
            entity.description,
            entity.website,
            entity.location,
            entity.category,
        ):
            _polish_attributed(av)
        tags_out: list[str] = []
        for tag in entity.tags:
            s = _sanitize_text(tag)
            if s:
                tags_out.append(s)
        entity.tags = tags_out
        for ev in entity.evidence:
            _polish_evidence_item(ev)


class LLMExtractor:
    def __init__(self, llm: StructuredLLM, settings: Settings):
        self._llm = llm
        self._settings = settings

    async def extract(
        self,
        plan: QueryPlan,
        evidences: list[Evidence],
    ) -> list[EntityResult]:
        if not evidences:
            return []

        chunks = chunk_evidences_by_source_index(evidences)
        parallel = self._settings.llm_extract_parallelism
        logger.info(
            "LLMExtractor query=%r evidence=%s chunks=%s parallelism=%s",
            plan.query,
            len(evidences),
            len(chunks),
            parallel,
        )
        if parallel <= 1 or len(chunks) <= 1:
            results = await self._extract_single(plan, evidences, max_entities=None)
            _polish_extraction_results(results, plan)
            logger.info("LLMExtractor single_call entities=%s", len(results))
            return results

        n = len(chunks)
        per_chunk_cap = max(1, (plan.max_results + n - 1) // n)
        semaphore = asyncio.Semaphore(parallel)

        async def one_chunk(chunk: list[Evidence]) -> list[EntityResult]:
            async with semaphore:
                return await self._extract_single(plan, chunk, max_entities=per_chunk_cap)

        parts = await asyncio.gather(*[one_chunk(c) for c in chunks], return_exceptions=True)
        merged: list[EntityResult] = []
        errors: list[BaseException] = []
        for i, res in enumerate(parts):
            if isinstance(res, BaseException):
                logger.warning(
                    "LLM extraction chunk %s failed (%s): %s",
                    i,
                    type(res).__name__,
                    res,
                )
                errors.append(res)
                continue
            merged.extend(res)

        if not merged and errors:
            logger.warning(
                "All %s LLM chunks failed; retrying single batched request",
                len(errors),
            )
            try:
                merged = await self._extract_single(plan, evidences, max_entities=None)
            except Exception:
                raise errors[0]

        _normalize_entity_evidence(merged, evidences)
        _polish_extraction_results(merged, plan)
        logger.info("LLMExtractor parallel entities=%s", len(merged))
        return merged

    async def _extract_single(
        self,
        plan: QueryPlan,
        evidences: list[Evidence],
        *,
        max_entities: int | None,
    ) -> list[EntityResult]:
        user_prompt = self._build_prompt(plan, evidences, max_entities=max_entities)
        t0 = time.perf_counter()
        payload = await self._llm.generate_json(
            system_prompt=_LLM_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            json_schema=ExtractionEnvelope.model_json_schema(),
        )
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        parsed = ExtractionEnvelope.model_validate(payload)
        _normalize_entity_evidence(parsed.results, evidences)
        logger.info(
            "LLMExtractor._extract_single ms=%s entities=%s",
            elapsed_ms,
            len(parsed.results),
        )
        return parsed.results

    def _build_prompt(
        self,
        plan: QueryPlan,
        evidences: list[Evidence],
        *,
        max_entities: int | None = None,
    ) -> str:
        evidence_json = json.dumps(
            [evidence.model_dump(mode="json") for evidence in evidences],
            ensure_ascii=True,
        )
        attrs = ", ".join(plan.target_attributes)
        valid_ids = ", ".join(e.evidence_id for e in evidences) if evidences else "(none)"
        entity_cap = max_entities if max_entities is not None else plan.max_results

        return (
            f"## User query\n{plan.query}\n\n"
            f"## Expected entity type\n{plan.entity_type}\n\n"
            f"## Maximum entities to return\n{entity_cap}\n"
            "Return up to this many distinct entities when the evidence supports that many "
            "(e.g. separate companies in a listicle). Prefer quality over quantity.\n\n"
            f"## Attributes to prioritize\n{attrs}\n\n"
            f"## Valid evidence ids (cite only these)\n{valid_ids}\n\n"
            "## Evidence bundle (JSON)\n"
            "Each item has evidence_id, url, title, text, section, and kind. "
            "Prefer kind=page when choosing facts; use search snippets when page text is thin.\n\n"
            f"{evidence_json}\n\n"
            "## Output\n"
            "Return JSON only: an object with key \"results\" whose value is an array of entities, "
            "each following the schema the API enforces (AttributedValue objects for name, description, "
            "website, location, category; string array for tags). "
            "Copy each cited Evidence object into the entity's `evidence` array in full—do not leave it empty."
        )


class ResilientExtractor:
    def __init__(self, primary: Extractor, fallback: Extractor):
        self._primary = primary
        self._fallback = fallback

    async def extract(
        self,
        plan: QueryPlan,
        evidences: list[Evidence],
    ) -> list[EntityResult]:
        try:
            results = await self._primary.extract(plan, evidences)
            if results:
                return results
            logger.warning("Primary extractor empty; heuristic fallback query=%r", plan.query)
            return await self._fallback.extract(plan, evidences)
        except Exception:
            logger.exception("Primary extractor failed; heuristic fallback query=%r", plan.query)
            return await self._fallback.extract(plan, evidences)


def build_extractor(settings: Settings, client: httpx.AsyncClient) -> Extractor:
    heuristic = HeuristicExtractor()
    llm = build_llm_client(settings, client)
    if llm:
        provider = settings.selected_llm_provider()
        model = (
            settings.effective_openai_model_extract
            if provider == "openai"
            else settings.effective_gemini_model_extract
        )
        logger.info(
            "Extractor LLM=%s model=%s parallelism=%s",
            provider,
            model,
            settings.llm_extract_parallelism,
        )
        return ResilientExtractor(
            primary=LLMExtractor(llm, settings),
            fallback=heuristic,
        )
    logger.warning("No LLM key; HeuristicExtractor only (set OPENAI_API_KEY or GEMINI_API_KEY)")
    return heuristic
