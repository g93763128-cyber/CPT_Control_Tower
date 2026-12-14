"""Operational health endpoints for Windows service/reverse-proxy monitoring."""
from fastapi import APIRouter
from datetime import datetime, timezone
from app.core.config import settings, PLANT_GROUPS, SUPPLY_PR_PREFIXES
from app.core.logging_config import logger

router = APIRouter(tags=["operations"])

@router.get("/health/live")
def liveness():
    return {"status": "alive", "service": "jsw-prpo-control-tower", "utc": datetime.now(timezone.utc).isoformat()}

@router.get("/health/ready")
def readiness():
    # Import lazily to avoid circular initialization; a failed DB check returns 503.
    from app.legacy import db, _import_state
    try:
        with db() as conn:
            conn.execute("SELECT 1").fetchone()
            latest = conn.execute("SELECT report_date, imported_at FROM snapshot_runs ORDER BY report_date DESC, id DESC LIMIT 1").fetchone()
        return {"status": "ready", "database": "ok", "latest_snapshot": dict(latest) if latest else None,
                "import_running": bool(_import_state.get("running")), "utc": datetime.now(timezone.utc).isoformat()}
    except Exception as exc:
        logger.exception("Readiness check failed")
        from fastapi import HTTPException
        raise HTTPException(status_code=503, detail="Service dependencies are not ready") from exc

@router.get("/api/system/capabilities")
def capabilities():
    return {"environment": settings.environment, "plant_groups": {k: list(v) for k, v in PLANT_GROUPS.items()},
            "supply_pr_prefixes": list(SUPPLY_PR_PREFIXES), "import_worker_enabled": settings.import_worker_enabled,
            "retention_days": settings.retention_days, "max_import_workers": settings.max_import_workers,
            "department_mapping_status": "awaiting_user_approved_master_mapping"}
