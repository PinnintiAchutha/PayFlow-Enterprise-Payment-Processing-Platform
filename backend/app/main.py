"""FastAPI application factory for PayFlow Enterprise Payment Processing Platform."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.router import api_router
from app.api.v1.health import router as health_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.core.openapi import configure_openapi
from app.middleware.api_usage import APIUsageTelemetryMiddleware
from app.middleware.error_handler import register_exception_handlers
from app.middleware.rate_limit import RateLimitMiddleware
from app.middleware.request_context import RequestContextMiddleware
from app.middleware.security_headers import (
    CSRFProtectionMiddleware,
    SecurityHeadersMiddleware,
)
from app.middleware.versioning import APIVersioningMiddleware
from app.web.routes import STATIC_DIR
from app.web.routes import router as web_router

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage startup and shutdown lifecycle hooks."""
    settings = get_settings()
    logger.info(
        "Starting %s v%s (%s)",
        settings.app_name,
        settings.app_version,
        settings.environment,
    )
    yield
    logger.info("Shutting down %s", settings.app_name)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construct and configure the FastAPI application instance."""
    cfg = settings or get_settings()
    configure_logging(level=cfg.log_level, log_format=cfg.log_format)

    app = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        description=(
            "Enterprise payment processing simulation platform with double-entry ledger, "
            "wallet controls, rule-based fraud detection, settlements, and reconciliation."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(CSRFProtectionMiddleware)
    app.add_middleware(RateLimitMiddleware, settings=cfg)
    app.add_middleware(APIUsageTelemetryMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(APIVersioningMiddleware)
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    app.include_router(health_router)
    app.include_router(api_router)
    app.include_router(web_router)
    configure_openapi(app, cfg)

    return app


app = create_app()
