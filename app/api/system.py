"""Operational health endpoints for Windows service/reverse-proxy monitoring."""
from fastapi import APIRouter
from datetime import datetime, timezone
from pydantic import BaseModel
from app.core.config import settings, PLANT_GROUPS, SUPPLY_PR_PREFIXES
from app.core.logging_config import logger
from app.core.middleware import get_runtime_metrics

router = APIRouter(tags=["operations"])


class LivenessResponse(BaseModel):
    status: str
    service: str
    utc: str


class MetricsResponse(BaseModel):
    requests_total: int
    errors_total: int
    slow_requests_total: int
    rate_limited_total: int
    sample_count: int
    p50_ms: float
    p95_ms: float
    p99_ms: float
    slow_threshold_ms: int
    rate_limit_per_minute: int


@router.get("/health/live", response_model=LivenessResponse)
def liveness():
    return {"status": "alive", "service": "jsw-prpo-control-tower", "utc": datetime.now(timezone.utc).isoformat()}

@router.get("/health/ready")
def readiness():
    # Import lazily to avoid circular initialization; a failed DB check returns 503.
    from app.database.sqlserver import db
    try:
        with db() as conn:
            conn.execute("SELECT 1").fetchone()
            latest = conn.execute("SELECT report_date, imported_at FROM snapshot_runs ORDER BY report_date DESC, id DESC LIMIT 1").fetchone()
            from app.database.migrations import assert_schema_current
            schema_version = assert_schema_current(conn)
        return {"status": "ready", "database": "ok", "schema_version": schema_version,
                "latest_snapshot": dict(latest) if latest else None,
                "utc": datetime.now(timezone.utc).isoformat()}
    except Exception as exc:
        logger.exception("Readiness check failed")
        from fastapi import HTTPException
        raise HTTPException(status_code=503, detail="Service dependencies are not ready") from exc

@router.get("/api/system/capabilities")
def capabilities():
    return {"environment": settings.environment, "plant_groups": {k: list(v) for k, v in PLANT_GROUPS.items()},
            "supply_pr_prefixes": list(SUPPLY_PR_PREFIXES), "database_backend": "sqlserver",
            "auth_provider": settings.auth_provider,
            "department_mapping_status": "awaiting_user_approved_master_mapping"}


@router.get("/api/system/version")
def system_version():
    """Expose deployed application and SQL schema versions for diagnostics."""
    from app.database.sqlserver import db
    from app.legacy import BUILD_ID
    try:
        with db() as conn:
            from app.database.migrations import assert_schema_current
            schema_version = assert_schema_current(conn)
    except Exception as exc:
        logger.exception("Unable to read schema version")
        from fastapi import HTTPException
        raise HTTPException(status_code=503, detail="Schema version is unavailable; run database migrations.") from exc
    return {"service": "jsw-prpo-control-tower", "build_id": BUILD_ID,
            "schema_version": schema_version, "api_version": "1"}


@router.get("/api/system/metrics", response_model=MetricsResponse)
def system_metrics():
    """Expose bounded in-memory API latency (p50/p95/p99) and error counters."""
    return get_runtime_metrics()
