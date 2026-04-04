from __future__ import annotations

from dataclasses import dataclass

import httpx
from fastapi import APIRouter, FastAPI, HTTPException, Request

from app.cache import CacheStore, SQLiteCache
from app.config import Settings, get_settings
from app.extract import build_extractor
from app.fetch import PageFetcher
from app.frontend import build_frontend_router, build_static_files
from app.logging import configure_logging, get_logger
from app.models import SearchRequest, SearchResponse
from app.pipeline import SearchPipeline
from app.query import QueryPlanner
from app.rank import EntityRanker
from app.search import SearchError, build_search_provider

logger = get_logger("api")


@dataclass
class ServiceContainer:
    settings: Settings
    cache: CacheStore
    http_client: httpx.AsyncClient
    pipeline: SearchPipeline

    async def close(self) -> None:
        await self.http_client.aclose()
        await self.cache.close()


def create_services(settings: Settings | None = None) -> ServiceContainer:
    settings = settings or get_settings()
    configure_logging()
    http_client = httpx.AsyncClient()
    cache = SQLiteCache(settings.cache_path)
    search_provider = build_search_provider(settings, http_client)
    fetcher = PageFetcher(http_client, settings)
    extractor = build_extractor(settings, http_client)
    pipeline = SearchPipeline(
        settings=settings,
        cache=cache,
        planner=QueryPlanner(),
        search_provider=search_provider,
        fetcher=fetcher,
        extractor=extractor,
        ranker=EntityRanker(),
    )
    return ServiceContainer(
        settings=settings,
        cache=cache,
        http_client=http_client,
        pipeline=pipeline,
    )


def build_router() -> APIRouter:
    router = APIRouter()

    @router.get("/health")
    async def health(request: Request) -> dict[str, str | bool]:
        services: ServiceContainer = request.app.state.services
        llm_provider = services.settings.selected_llm_provider()
        return {
            "status": "ok",
            "search_provider": "serpapi",
            "llm_provider": llm_provider or "heuristic_only",
            "llm_configured": bool(
                services.settings.openai_api_key
                or services.settings.gemini_api_key
            ),
        }

    @router.post("/search", response_model=SearchResponse)
    async def search(request_body: SearchRequest, request: Request) -> SearchResponse:
        services: ServiceContainer = request.app.state.services
        logger.info(
            "POST /search query_len=%s max_results=%s",
            len(request_body.query),
            request_body.max_results,
        )
        try:
            return await services.pipeline.run(request_body)
        except SearchError as exc:
            logger.warning(
                "Search provider error for query=%r: %s",
                request_body.query,
                exc,
            )
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except httpx.HTTPError as exc:
            logger.exception(
                "Upstream HTTP failure for query=%r: %s",
                request_body.query,
                exc,
            )
            raise HTTPException(
                status_code=502,
                detail="Upstream request failed. Check server logs for provider details.",
            ) from exc
        except Exception as exc:
            logger.exception(
                "Unexpected failure while processing query=%r: %s",
                request_body.query,
                exc,
            )
            raise HTTPException(
                status_code=500,
                detail="Unexpected server error. Check server logs for details.",
            ) from exc

    return router


def create_app(*, lifespan=None) -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
    )
    app.mount("/static", build_static_files(), name="static")
    app.include_router(build_frontend_router())
    app.include_router(build_router())
    return app
