from __future__ import annotations

from typing import Protocol

import httpx

from app.config import Settings
from app.logging import get_logger
from app.models import SearchHit

logger = get_logger("search")


class SearchError(RuntimeError):
    pass


class SearchProvider(Protocol):
    async def search(self, query: str, *, limit: int) -> list[SearchHit]:
        ...


class SerpAPIProvider:
    def __init__(self, client: httpx.AsyncClient, settings: Settings):
        self._client = client
        self._settings = settings

    async def search(self, query: str, *, limit: int) -> list[SearchHit]:
        api_key = self._settings.serpapi_api_key
        if not api_key:
            raise SearchError("SerpAPI key is not configured.")

        params = {
            "q": query,
            "api_key": api_key,
            "num": min(limit, 20),
            "engine": "google",
        }
        logger.info("SerpAPI query=%r limit=%s", query, min(limit, 20))

        response = None
        attempts = self._settings.search_retry_count + 1
        for attempt in range(1, attempts + 1):
            try:
                response = await self._client.get(
                    self._settings.serpapi_base_url,
                    params=params,
                    timeout=self._settings.search_timeout_ms / 1000,
                )
                response.raise_for_status()
                break
            except httpx.ReadTimeout as exc:
                logger.warning(
                    "SerpAPI timeout query=%r attempt=%s/%s timeout_ms=%s",
                    query,
                    attempt,
                    attempts,
                    self._settings.search_timeout_ms,
                )
                if attempt == attempts:
                    raise SearchError(
                        "SerpAPI timed out before returning results. Please try again."
                    ) from exc
            except httpx.HTTPStatusError as exc:
                logger.error(
                    "SerpAPI HTTP %s query=%r body=%r",
                    exc.response.status_code,
                    query,
                    exc.response.text[:500],
                )
                raise SearchError(
                    f"SerpAPI returned HTTP {exc.response.status_code}. Check your API key or quota."
                ) from exc
            except httpx.HTTPError as exc:
                logger.error(
                    "SerpAPI request failed query=%r error=%s",
                    query,
                    exc,
                )
                raise SearchError("SerpAPI request failed. Check connectivity and try again.") from exc

        if response is None:
            raise SearchError("SerpAPI did not return a response.")
        payload = response.json()
        raw_results = payload.get("organic_results", [])

        hits: list[SearchHit] = []
        for index, item in enumerate(raw_results, start=1):
            url = item.get("link")
            title = item.get("title")
            if not url or not title:
                continue
            hits.append(
                SearchHit(
                    title=title,
                    url=url,
                    snippet=item.get("snippet") or "",
                    rank=index,
                    query_variant=query,
                )
            )
        logger.info("SerpAPI returned %s results for query=%r", len(hits), query)
        return hits


def build_search_provider(
    settings: Settings,
    client: httpx.AsyncClient,
) -> SearchProvider:
    return SerpAPIProvider(client, settings)
