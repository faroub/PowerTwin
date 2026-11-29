"""PowerTwin BESS Platform - FastAPI Main Entrypoint."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.api import health, router
from backend.app.core.auth_development import warn_if_dev_password_ignored_in_production
from backend.app.core.config import settings
from backend.app.core.logging import setup_logging
from backend.app.core.operator_journal import close_operator_journal
from backend.app.core.safety import get_safety_report, validate_safety_invariants
from backend.app.historian.wiring import (
    flush_historian,
    run_historian_flush_loop,
    start_historian_recorder,
    stop_historian_recorder,
)
from backend.app.simulation.application import close_simulation, init_simulation
from backend.app.warranty.wiring import start_warranty_recorder, stop_warranty_recorder


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Lifespan context manager for startup and shutdown events."""
    setup_logging(log_level=settings.LOG_LEVEL, json_logs=settings.JSON_LOGS)
    validate_safety_invariants()
    warn_if_dev_password_ignored_in_production()
    safety_report = get_safety_report()
    print("===========================================================")
    print(f"  STARTING {settings.PROJECT_NAME}")
    print(f"  MODE: {safety_report['application_mode']}")
    print(f"  SAFETY STATUS: {safety_report['safety_status']}")
    print("===========================================================")
    init_simulation(app)
    start_historian_recorder(app)
    start_warranty_recorder(app)
    flush_task = asyncio.create_task(
        run_historian_flush_loop(app, settings.HISTORIAN_FLUSH_INTERVAL_S)
    )
    try:
        yield
    finally:
        print("Shutting down PowerTwin BESS Platform.")
        flush_task.cancel()
        try:
            await flush_task
        except asyncio.CancelledError:
            pass
        stop_warranty_recorder(app)
        stop_historian_recorder(app)
        await flush_historian(app)
        close_simulation(app)
        close_operator_journal()


def create_application() -> FastAPI:
    """Application factory for FastAPI instance."""
    app = FastAPI(
        title=settings.PROJECT_NAME,
        description="Modular BESS Simulator and Emulator Platform (SIMULATION ONLY)",
        version="0.1.0",
        openapi_url=f"{settings.API_V1_STR}/openapi.json",
        docs_url=f"{settings.API_V1_STR}/docs",
        redoc_url=f"{settings.API_V1_STR}/redoc",
        lifespan=lifespan,
    )

    # Configure Restrictive CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    # Include Routers
    app.include_router(health.router)
    app.include_router(router.api_v1_router, prefix=settings.API_V1_STR)

    return app


app = create_application()
