"""Builds a FastAPI app with everything every OutageLab service needs:
health checks, metrics, chaos switches and JSON logging."""

import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from . import chaos
from .observability import make_metrics_middleware, metrics_endpoint, setup_logging

VERSION = os.getenv("APP_VERSION", "dev")
STARTUP_RETRIES = int(os.getenv("STARTUP_RETRIES", "30"))


def create_service(name: str, health_check=None, on_startup=None) -> tuple[FastAPI, object]:
    """on_startup: optional function run once when the service starts (e.g. create tables)."""
    logger = setup_logging(name)

    @asynccontextmanager
    async def lifespan(app):
        # Bad-deploy scenario: a release that crashes as soon as it starts.
        # Kubernetes keeps the old version serving while the new pods crash-loop.
        if os.getenv("FAULTY_RELEASE") == "1":
            logger.error("faulty release: crashing on startup")
            raise RuntimeError("faulty release")

        # The database may still be starting (common in Kubernetes), so retry for a while.
        if on_startup is not None:
            for attempt in range(1, STARTUP_RETRIES + 1):
                try:
                    on_startup()
                    break
                except Exception as e:  # noqa: BLE001
                    if attempt == STARTUP_RETRIES:
                        raise
                    logger.warning(f"startup attempt {attempt} failed ({type(e).__name__})")
                    time.sleep(2)
        logger.info(f"started version {VERSION}")
        yield

    app = FastAPI(title=f"OutageLab {name}", lifespan=lifespan)
    chaos.install(app)

    # Order matters: metrics wraps chaos, so injected slowness and errors show up in the metrics.
    app.middleware("http")(chaos.chaos_middleware)
    app.middleware("http")(make_metrics_middleware(name))

    app.include_router(chaos.router)
    app.add_api_route("/metrics", metrics_endpoint(name), methods=["GET"], include_in_schema=False)

    @app.get("/health/live")
    def live():
        """Liveness: is the process running and answering? Failing it gets the container restarted.
        It ignores the database on purpose: restarting won't fix a database outage."""
        return {"status": "ok", "service": name, "version": VERSION}

    @app.get("/health")
    def health():
        """Readiness: can this service do its job right now (database reachable)?
        Failing it takes the pod out of traffic until it recovers, without restarting it."""
        if health_check is not None:
            ok, detail = health_check()
            if not ok:
                return JSONResponse({"status": "unhealthy", "service": name, **detail}, 503)
        return {"status": "ok", "service": name, "version": VERSION}

    return app, logger
