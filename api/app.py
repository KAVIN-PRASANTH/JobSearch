"""FastAPI application factory serving REST endpoints and built React dashboard."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from api.routes.applications import router as applications_router
from api.routes.jobs import router as jobs_router
from api.routes.sources import router as sources_router
from api.routes.system import router as system_router
from api.routes.whatsapp_webhook import router as whatsapp_router
from core.engine import JobHunterEngine
from core.scheduler import JobHunterScheduler


def create_app(
    engine: JobHunterEngine,
    *,
    scheduler: JobHunterScheduler | None = None,
    manage_scheduler_lifespan: bool = False,
) -> FastAPI:
    """Create configured FastAPI app bound to a JobHunterEngine."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if manage_scheduler_lifespan and scheduler is not None:
            scheduler.start(run_immediately=True)
        try:
            yield
        finally:
            if manage_scheduler_lifespan and scheduler is not None:
                scheduler.stop()

    app = FastAPI(
        title="Job Hunter Local Dashboard API",
        version=engine.settings.version,
        lifespan=lifespan,
    )

    app.state.engine = engine
    app.state.scheduler = scheduler

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(system_router, prefix="/api/system", tags=["system"])
    app.include_router(jobs_router, prefix="/api/jobs", tags=["jobs"])
    app.include_router(sources_router, prefix="/api/sources", tags=["sources"])
    app.include_router(
        applications_router, prefix="/api/applications", tags=["applications"]
    )
    app.include_router(whatsapp_router, prefix="/api/whatsapp", tags=["whatsapp"])

    @app.get("/api/health", tags=["system"])
    async def health_check() -> dict[str, str]:
        """Lightweight liveness probe returning immediately without disk I/O."""
        return {
            "status": "ok",
            "app": engine.settings.app_name,
            "version": engine.settings.version,
        }

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Response:
        svg = (
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'>"
            "<rect width='64' height='64' rx='14' fill='#0891b2'/>"
            "<text x='50%' y='54%' dominant-baseline='middle' text-anchor='middle' "
            "font-family='Arial' font-size='30' font-weight='bold' fill='white'>JH</text></svg>"
        )
        return Response(content=svg, media_type="image/svg+xml")

    dist_dir = engine.settings.frontend_dist_dir
    if dist_dir.exists() and (dist_dir / "index.html").exists():
        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="frontend")

    return app

