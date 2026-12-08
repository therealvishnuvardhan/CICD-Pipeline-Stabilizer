"""FastAPI application factory."""

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth, events, health, incidents, insights, repos, reviews, webhooks
from app.auth import current_actor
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
    # With GitHub sign-in on, every /api route needs an allowed user (repo code and logs are private).
    # With it off, current_actor just returns LOCAL_ACTOR.
    signed_in = [Depends(current_actor)]
    app.include_router(repos.router, dependencies=signed_in)
    app.include_router(incidents.router, dependencies=signed_in)
    app.include_router(reviews.router, dependencies=signed_in)
    app.include_router(insights.router, dependencies=signed_in)
    app.include_router(auth.router)
    app.include_router(events.router)
    return app


app = create_app()
