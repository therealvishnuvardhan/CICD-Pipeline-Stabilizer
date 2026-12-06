"""FastAPI application factory."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import events, health, incidents, repos, webhooks
from app.config import get_settings
from app.log import configure_logging


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)

    app = FastAPI(title="CI/CD Pipeline Stabilizer", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router)
    app.include_router(webhooks.router)
    app.include_router(repos.router)
    app.include_router(incidents.router)
    app.include_router(events.router)
    return app


app = create_app()
