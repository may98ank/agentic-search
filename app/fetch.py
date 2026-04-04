from __future__ import annotations

import asyncio
from typing import Iterable

import httpx
import trafilatura
from bs4 import BeautifulSoup

from app.config import Settings
from app.logging import get_logger
from app.models import FetchOutcome, PageDocument

logger = get_logger("fetch")


class PageFetcher:
    def __init__(self, client: httpx.AsyncClient, settings: Settings):
        self._client = client
        self._settings = settings

    async def fetch_many(self, urls: Iterable[str]) -> FetchOutcome:
        unique_urls = list(dict.fromkeys(urls))
        semaphore = asyncio.Semaphore(self._settings.fetch_concurrency)
        tasks = [self._fetch_with_limit(semaphore, url) for url in unique_urls]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        documents: list[PageDocument] = []
        completed = 0
        for result in results:
            if isinstance(result, PageDocument):
                documents.append(result)
                completed += 1
        failed_n = len(unique_urls) - completed
        if failed_n:
            logger.warning(
                "fetch_many: completed=%s failed=%s of attempted=%s",
                completed,
                failed_n,
                len(unique_urls),
            )
        return FetchOutcome(
            documents=documents,
            attempted=len(unique_urls),
            completed=completed,
            partial=completed < len(unique_urls),
        )

    async def _fetch_with_limit(
        self,
        semaphore: asyncio.Semaphore,
        url: str,
    ) -> PageDocument | None:
        async with semaphore:
            return await self.fetch_one(url)

    async def fetch_one(self, url: str) -> PageDocument | None:
        try:
            response = await self._client.get(
                url,
                follow_redirects=True,
                timeout=self._settings.fetch_timeout_ms / 1000,
                headers={"User-Agent": "CIIR-entity-search/1.0"},
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            logger.warning(
                "Page fetch returned HTTP %s for url=%s",
                exc.response.status_code,
                url,
            )
            return None
        except httpx.HTTPError as exc:
            logger.warning("Page fetch failed for url=%s: %s", url, exc)
            return None

        raw = response.text
        clean_text = self._extract_main_text(raw)
        if not clean_text:
            return None
        title = self._extract_title(raw) or url
        clipped = clean_text[: self._settings.page_text_char_limit]
        return PageDocument(
            url=str(response.url),
            title=title,
            clean_text=clipped,
            status_code=response.status_code,
        )

    def _extract_main_text(self, html: str) -> str:
        extracted = trafilatura.extract(
            html,
            include_links=False,
            include_tables=True,
            favor_precision=True,
        )
        if extracted:
            return self._compact_text(extracted)

        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()
        parts: list[str] = []
        for tag in soup.find_all(["h1", "h2", "h3", "p", "li"]):
            text = tag.get_text(" ", strip=True)
            if text:
                parts.append(text)
            if len(" ".join(parts)) >= self._settings.page_text_char_limit:
                break
        return self._compact_text("\n".join(parts))

    def _extract_title(self, html: str) -> str | None:
        soup = BeautifulSoup(html, "html.parser")
        title_tag = soup.find("title")
        if title_tag is None:
            return None
        title = title_tag.get_text(" ", strip=True)
        return title or None

    def _compact_text(self, text: str) -> str:
        lines = [line.strip() for line in text.splitlines()]
        collapsed = " ".join(line for line in lines if line)
        return " ".join(collapsed.split())
