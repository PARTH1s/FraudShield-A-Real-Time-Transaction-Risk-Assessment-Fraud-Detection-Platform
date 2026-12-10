import logging

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

from app.db.database import get_pool
from app.db.redis import get_redis

router = APIRouter(tags=["health"])
logger = logging.getLogger(__name__)


@router.get("/health")
def liveness() -> dict[str, str]:
    """The process is up. Does not touch dependencies."""
    return {"status": "ok"}


@router.get("/health/ready")
def readiness() -> JSONResponse:
    """Ready to serve traffic only if PostgreSQL and Redis both respond."""
    checks: dict[str, str] = {}

    # Borrow a connection here instead of using the get_db dependency, so that a database
    # outage is reported as 503 "unavailable" instead of failing the whole request.
    try:
        with get_pool().connection() as conn:
            conn.execute("SELECT 1")
        checks["database"] = "ok"
    except Exception:
        logger.exception("Database health check failed")
        checks["database"] = "unavailable"

    try:
        get_redis().ping()
        checks["redis"] = "ok"
    except Exception:
        logger.exception("Redis health check failed")
        checks["redis"] = "unavailable"

    healthy = all(v == "ok" for v in checks.values())
    return JSONResponse(
        status_code=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"status": "ok" if healthy else "degraded", "checks": checks},
    )
