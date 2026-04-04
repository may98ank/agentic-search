from __future__ import annotations

import asyncio
import time
from typing import Iterable

import httpx

from app.cache import CacheStore
from app.config import Settings
from app.extract import Extractor
from app.fetch import PageFetcher
from app.logging import get_logger
from app.models import Evidence, PageDocument, QueryPlan, SearchHit, SearchRequest, SearchResponse
from app.query import QueryPlanner
from app.rank import EntityRanker
from app.search import SearchProvider

logger = get_logger("pipeline")


class SearchPipeline:
    def __init__(
        self,
        *,
        settings: Settings,
        cache: CacheStore,
        planner: QueryPlanner,
        search_provider: SearchProvider,
        fetcher: PageFetcher,
        extractor: Extractor,
        ranker: EntityRanker,
    ):
        self._settings = settings
        self._cache = cache
        self._planner = planner
        self._search_provider = search_provider
        self._fetcher = fetcher
        self._extractor = extractor
        self._ranker = ranker

    async def run(self, request: SearchRequest) -> SearchResponse:
        started = time.perf_counter()
        logger.info("Search started query=%r max_results=%s", request.query, request.max_results)
        cache_key = self._query_cache_key(request.query, request.max_results)
        cached = await self._cache.get_json("query_response", cache_key)
        if cached:
            logger.info("Cache hit query=%r", request.query)
            return SearchResponse.model_validate(cached)

        plan = self._planner.plan(request.query, request.max_results)
        search_started = time.perf_counter()
        hits = await self._search(plan)
        search_elapsed = self._elapsed_ms(search_started)

        urls = [hit.url for hit in hits[: self._settings.top_k_urls]]
        fetch_started = time.perf_counter()
        documents, partial = await self._load_documents(urls)
        fetch_elapsed = self._elapsed_ms(fetch_started)

        extract_started = time.perf_counter()
        evidences = self._build_evidence_bundle(hits, documents)
        extracted = await self._extractor.extract(plan, evidences)
        ranked = self._ranker.rank(extracted, limit=request.max_results)
        extract_elapsed = self._elapsed_ms(extract_started)

        logger.info(
            "Search done hits=%s docs=%s evidences=%s entities=%s ranked=%s "
            "ms[search=%s fetch=%s extract=%s total=%s] partial=%s",
            len(hits),
            len(documents),
            len(evidences),
            len(extracted),
            len(ranked),
            search_elapsed,
            fetch_elapsed,
            extract_elapsed,
            self._elapsed_ms(started),
            partial,
        )

        response = SearchResponse(
            query=request.query,
            entity_type=plan.entity_type,
            results=ranked,
            partial=partial,
            timings_ms={
                "search": search_elapsed,
                "fetch": fetch_elapsed,
                "extract": extract_elapsed,
                "total": self._elapsed_ms(started),
            },
        )
        await self._cache.set_json(
            "query_response",
            cache_key,
            response.model_dump(mode="json"),
            ttl_seconds=self._settings.query_cache_ttl_seconds,
        )
        return response

    async def _search(self, plan: QueryPlan) -> list[SearchHit]:
        limit = max(self._settings.top_k_urls, plan.max_results)
        tasks = [
            self._search_provider.search(query_variant, limit=limit)
            for query_variant in plan.search_queries
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        hits: list[SearchHit] = []
        seen_urls: set[str] = set()
        failures: list[Exception] = []
        for result_set in results:
            if isinstance(result_set, Exception):
                failures.append(result_set)
                continue
            for hit in result_set:
                if hit.url in seen_urls:
                    continue
                seen_urls.add(hit.url)
                hits.append(hit)
                if len(hits) >= self._settings.top_k_urls:
                    if failures:
                        logger.warning(
                            "Search partial failures failed_variants=%s hits=%s",
                            len(failures),
                            len(hits),
                        )
                    return hits
        if hits:
            if failures:
                logger.warning(
                    "Search partial failures failed_variants=%s hits=%s",
                    len(failures),
                    len(hits),
                )
            return hits
        if failures:
            first_error = failures[0]
            if isinstance(first_error, httpx.HTTPError):
                raise first_error
            raise RuntimeError("All search queries failed.") from first_error
        return hits

    async def _load_documents(self, urls: Iterable[str]) -> tuple[list[PageDocument], bool]:
        url_list = list(urls)
        cached_documents: list[PageDocument] = []
        missing_urls: list[str] = []
        for url in url_list:
            cached = await self._cache.get_json("page_document", url)
            if cached:
                cached_documents.append(PageDocument.model_validate(cached))
            else:
                missing_urls.append(url)

        if not missing_urls:
            return cached_documents, False

        timeout_seconds = max(self._settings.request_deadline_ms / 1000 - 1.0, 0.5)
        try:
            fetch_outcome = await asyncio.wait_for(
                self._fetcher.fetch_many(missing_urls),
                timeout=timeout_seconds,
            )
        except asyncio.TimeoutError:
            logger.warning(
                "Fetch timed out urls=%s cap_s=%.2f",
                len(missing_urls),
                timeout_seconds,
            )
            return cached_documents, True

        for document in fetch_outcome.documents:
            await self._cache.set_json(
                "page_document",
                document.url,
                document.model_dump(mode="json"),
                ttl_seconds=self._settings.page_cache_ttl_seconds,
            )
        return cached_documents + fetch_outcome.documents, fetch_outcome.partial

    def _build_evidence_bundle(
        self,
        hits: list[SearchHit],
        documents: list[PageDocument],
    ) -> list[Evidence]:
        evidences: list[Evidence] = []
        for index, hit in enumerate(hits, start=1):
            if not hit.snippet:
                continue
            evidences.append(
                Evidence(
                    evidence_id=f"search-{index}",
                    url=hit.url,
                    title=hit.title,
                    text=hit.snippet[: self._settings.evidence_text_char_limit],
                    section="search_snippet",
                    kind="search",
                )
            )
        for index, document in enumerate(documents, start=1):
            evidences.append(
                Evidence(
                    evidence_id=f"page-{index}",
                    url=document.url,
                    title=document.title,
                    text=document.clean_text[: self._settings.evidence_text_char_limit],
                    section="page_content",
                    kind="page",
                )
            )
        return evidences

    def _query_cache_key(self, query: str, max_results: int) -> str:
        return f"{query.strip().lower()}::{max_results}"

    def _elapsed_ms(self, started: float) -> int:
        return int((time.perf_counter() - started) * 1000)
