"""FastAPI application entry point.

Run: uvicorn backend.main:app --reload
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from backend.api import (
    admin_routes,
    agent_routes,
    auth_routes,
    document_routes,
    grievance_routes,
    user_routes,
)
from backend.core.config import get_settings
from backend.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    CareAIError,
    ConflictError,
    DatabaseError,
    NotFoundError,
    ValidationFailure,
)
from backend.database import mongodb
from backend.database.setup import initialise_database
from backend.observability import metrics
from backend.observability.logging import configure_logging, get_logger
from backend.observability.tracing import setup_opentelemetry

logger = get_logger("api")

_STATUS_BY_EXCEPTION: dict[type[CareAIError], int] = {
    AuthenticationError: 401,
    AuthorizationError: 403,
    NotFoundError: 404,
    ConflictError: 409,
    ValidationFailure: 422,
    DatabaseError: 503,
}


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    mongodb.ping()
    initialise_database(mongodb.get_database(settings))
    logger.info("startup_complete", db=settings.db_name)
    yield
    mongodb.close_client()
    logger.info("shutdown_complete")


app = FastAPI(title="CARE AI", version="0.1.0", lifespan=lifespan)
app.include_router(auth_routes.router)
app.include_router(user_routes.router)
app.include_router(grievance_routes.router)
app.include_router(grievance_routes.customers_router)
app.include_router(document_routes.router)
app.include_router(agent_routes.router)
app.include_router(admin_routes.router)
setup_opentelemetry(app)  # no-op unless OTEL_EXPORTER_OTLP_TRACES_ENDPOINT is set


@app.exception_handler(CareAIError)
async def care_error_handler(_request: Request, exc: CareAIError) -> JSONResponse:
    status_code = next((s for t, s in _STATUS_BY_EXCEPTION.items() if isinstance(exc, t)), 500)
    headers = {"WWW-Authenticate": "Bearer"} if status_code == 401 else None
    detail = str(exc) if status_code != 500 else "Internal server error"
    return JSONResponse({"detail": detail}, status_code=status_code, headers=headers)


_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


@app.middleware("http")
async def observe_requests(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Request ID, structured access log and Prometheus metrics.

    Bodies and headers are never logged. Metrics use the route template (for example
    ``/grievances/{ticket_id}``), so ticket IDs do not create new label values.
    """
    inbound = request.headers.get("x-request-id", "")
    request_id = inbound if _SAFE_REQUEST_ID.match(inbound) else uuid.uuid4().hex
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id)

    start = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        elapsed = time.perf_counter() - start
        route = getattr(request.scope.get("route"), "path", None) or "unmatched"
        metrics.HTTP_REQUESTS.labels(request.method, route, str(status_code)).inc()
        metrics.HTTP_LATENCY.labels(route).observe(elapsed)
        logger.info(
            "http_request", method=request.method, route=route, path=request.url.path,
            status=status_code, latency_ms=round(elapsed * 1000, 1),
        )
        structlog.contextvars.clear_contextvars()


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    mongodb.ping()
    return {"status": "ok"}
