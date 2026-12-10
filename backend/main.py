"""ContractMesh FastAPI entrypoint with middleware, timeouts, structured logging, and SPA hosting."""

import asyncio
import logging
from pathlib import Path
import time
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.config import Settings, get_settings
from backend.database import Database
from backend.ml_risk_model import RegressionRiskEngine
from backend.routes import apps, ml, plans
from backend.seed_data import seed_database
from backend.services import ContractMeshService

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


def create_app(settings: Settings | None = None, seed: bool = True) -> FastAPI:
    cfg = settings or get_settings()
    logging.basicConfig(
        level=getattr(logging, cfg.log_level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    )
    logger = logging.getLogger("contractmesh")

    app = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        description="Cross-Layer Contract Graph, Real Code Parser, Live Dry-Run Patch Compiler, Transactional State Machine, and Multi-Model ML Regression-Risk Engine.",
    )

    origins = [o.strip() for o in cfg.cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Idempotency-Key"],
    )

    db = Database(cfg.db_path)
    risk_engine = RegressionRiskEngine()
    service = ContractMeshService(db=db, risk_engine=risk_engine)

    app.state.settings = cfg
    app.state.db = db
    app.state.risk_engine = risk_engine
    app.state.service = service

    if seed:
        seeded = seed_database(db, service, force_reset=False)
        prod_auc = risk_engine.evaluation_report["production_metrics"]["roc_auc"]
        logger.info(
            "ContractMesh ready (seeded=%s, selected_model=%s, prod_auc=%.4f)",
            seeded,
            risk_engine.selected_model_name,
            prod_auc,
        )

    @app.middleware("http")
    async def request_guard_and_logging(request: Request, call_next):
        start = time.perf_counter()
        try:
            response = await asyncio.wait_for(call_next(request), timeout=cfg.request_timeout_seconds)
        except asyncio.TimeoutError:
            logger.error("Request timed out: %s %s", request.method, request.url.path)
            return JSONResponse(status_code=504, content={"detail": "Request timed out."})
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        response.headers["X-Process-Time-Ms"] = f"{elapsed_ms:.1f}"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/"):
            logger.info("%s %s -> %d (%.1fms)", request.method, request.url.path, response.status_code, elapsed_ms)
        return response

    @app.get("/api/health", tags=["system"])
    def health_check() -> dict:
        return {
            "status": "ok",
            "service": cfg.app_name,
            "version": cfg.app_version,
            "selected_ml_model": risk_engine.selected_model_name,
            "ml_prod_auc": risk_engine.evaluation_report["production_metrics"]["roc_auc"],
        }

    app.include_router(apps.router)
    app.include_router(plans.router)
    app.include_router(ml.router)

    if FRONTEND_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

        @app.get("/", include_in_schema=False)
        def serve_index() -> FileResponse:
            return FileResponse(str(FRONTEND_DIR / "index.html"))

    return app


app = create_app()
