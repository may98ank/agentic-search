from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import create_app, create_services


@asynccontextmanager
async def lifespan(app: FastAPI):
    services = create_services()
    app.state.services = services
    try:
        yield
    finally:
        await services.close()


app = create_app(lifespan=lifespan)
