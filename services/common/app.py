"""Builds a FastAPI app with everything every OutageLab service needs:
health check, metrics, chaos switches and JSON logging."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from . import chaos
from .observability import make_metrics_middleware, metrics_endpoint, setup_logging


def create_service(name: str, health_check=None, on_startup=None) -> tuple[FastAPI, object]:
    """on_startup: optional function run once when the service starts (e.g. create tables)."""
    logger = setup_logging(name)

    @asynccontextmanager
    async def lifespan(app):
        if on_startup is not None:
            on_startup()
        logger.info("started")
        yield

    app = FastAPI(title=f"OutageLab {name}", lifespan=lifespan)
    chaos.install(app)

    # Order matters: metrics wraps chaos, so injected slowness and errors show up in the metrics.
    app.middleware("http")(chaos.chaos_middleware)
    app.middleware("http")(make_metrics_middleware(name))

    app.include_router(chaos.router)
    app.add_api_route("/metrics", metrics_endpoint(name), methods=["GET"], include_in_schema=False)

    @app.get("/health")
    def health():
        """Used by Docker and Kubernetes to decide if this service is alive and ready."""
        if health_check is not None:
            ok, detail = health_check()
            if not ok:
                from fastapi.responses import JSONResponse

                return JSONResponse({"status": "unhealthy", "service": name, **detail}, 503)
        return {"status": "ok", "service": name}

    return app, logger
