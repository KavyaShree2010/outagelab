"""Metrics and logging shared by every service.

Prometheus scrapes /metrics. These three numbers are what on-call engineers watch:
  requests (how much traffic), errors (how many fail), latency (how slow).
"""

import json
import logging
import sys
import time

from fastapi import Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

from . import chaos

REQUESTS = Counter(
    "outagelab_requests_total", "HTTP requests handled", ["service", "path", "status"]
)
LATENCY = Histogram(
    "outagelab_request_duration_seconds",
    "Time spent handling a request",
    ["service", "path"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
CHAOS_ACTIVE = Gauge("outagelab_chaos_active", "Chaos switches currently on", ["service", "kind"])


def setup_logging(service: str) -> logging.Logger:
    """One JSON object per log line, so logs are easy to search later."""

    class JsonFormatter(logging.Formatter):
        def format(self, record):
            return json.dumps(
                {
                    "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
                    "service": service,
                    "level": record.levelname,
                    "message": record.getMessage(),
                }
            )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger(service)
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    return logger


def make_metrics_middleware(service: str):
    async def metrics_middleware(request: Request, call_next):
        start = time.perf_counter()
        # Use the route template (/orders/{id}) not the raw URL, so metrics don't explode in size.
        try:
            response = await call_next(request)
            status = response.status_code
        except Exception:
            status = 500
            raise
        finally:
            route = request.scope.get("route")
            path = getattr(route, "path", request.url.path)
            if path != "/metrics":
                REQUESTS.labels(service, path, str(status)).inc()
                LATENCY.labels(service, path).observe(time.perf_counter() - start)
        return response

    return metrics_middleware


def metrics_endpoint(service: str):
    def metrics(request: Request):
        s = chaos.get_state(request)
        CHAOS_ACTIVE.labels(service, "latency").set(1 if s.latency_ms else 0)
        CHAOS_ACTIVE.labels(service, "errors").set(1 if s.error_rate else 0)
        CHAOS_ACTIVE.labels(service, "leak").set(1 if s.leak_kb_per_req else 0)
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return metrics
