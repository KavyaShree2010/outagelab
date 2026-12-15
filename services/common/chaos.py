"""Chaos switches built into every service.

The chaos engine flips these switches over HTTP to simulate real failures:
  latency_ms       -> every request is slowed down (a struggling dependency)
  error_rate       -> a share of requests fail with HTTP 500 (a buggy release)
  leak_kb_per_req  -> each request leaks memory until the container is killed (a memory leak)
  crash            -> the process exits immediately (a crashed service)

The endpoints are protected by a shared token so only the chaos engine can use them.
"""

import asyncio
import os
import random

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

CHAOS_TOKEN = os.getenv("CHAOS_TOKEN", "local-chaos-token")


class ChaosState(BaseModel):
    latency_ms: int = Field(0, ge=0, le=30_000)
    error_rate: float = Field(0.0, ge=0.0, le=1.0)
    leak_kb_per_req: int = Field(0, ge=0, le=10_240)


def get_state(request: Request) -> ChaosState:
    """Each service keeps its own switches, so breaking one service never touches another."""
    return request.app.state.chaos


def _leaked(request: Request) -> list[bytes]:
    return request.app.state.leaked  # memory we hold on purpose while a leak is active


def install(app) -> None:
    app.state.chaos = ChaosState()
    app.state.leaked = []


def _check_token(token: str | None) -> None:
    if token != CHAOS_TOKEN:
        raise HTTPException(status_code=403, detail="invalid chaos token")


router = APIRouter(prefix="/chaos", tags=["chaos"])


@router.get("")
def get_chaos(request: Request, x_chaos_token: str | None = Header(None)):
    _check_token(x_chaos_token)
    leaked_mb = round(sum(map(len, _leaked(request))) / 1_048_576, 1)
    return {**get_state(request).model_dump(), "leaked_mb": leaked_mb}


@router.post("")
def set_chaos(new: ChaosState, request: Request, x_chaos_token: str | None = Header(None)):
    _check_token(x_chaos_token)
    request.app.state.chaos = new
    return new


@router.delete("")
def reset_chaos(request: Request, x_chaos_token: str | None = Header(None)):
    _check_token(x_chaos_token)
    install(request.app)
    return request.app.state.chaos


@router.post("/crash")
def crash(x_chaos_token: str | None = Header(None)):
    _check_token(x_chaos_token)
    # Exit without cleanup, exactly like a real crash. Docker/Kubernetes restart the service.
    os._exit(1)


async def chaos_middleware(request: Request, call_next):
    """Applies the active chaos to every normal request (not to health, metrics or chaos calls)."""
    path = request.url.path
    if path.startswith(("/chaos", "/health", "/metrics")):
        return await call_next(request)

    state = get_state(request)
    if state.latency_ms:
        await asyncio.sleep(state.latency_ms / 1000)
    if state.leak_kb_per_req:
        _leaked(request).append(b"x" * state.leak_kb_per_req * 1024)
    if state.error_rate and random.random() < state.error_rate:
        return JSONResponse({"detail": "chaos: injected failure"}, status_code=500)

    return await call_next(request)
