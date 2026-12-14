"""Central, typed runtime configuration and confirmed JSW plant scope."""
from __future__ import annotations
import os
from dataclasses import dataclass
from pathlib import Path

PLANT_GROUPS: dict[str, tuple[str, ...]] = {
    "Dolvi": ("1007", "1020", "1021", "9041", "9042"),
    "Anjar Gujrat": ("1029",),
    "Salav": ("1811",),
}
SUPPLY_PR_PREFIXES: tuple[str, ...] = ("160", "084")
MISSING_CREATOR_VALUE = "-"

@dataclass(frozen=True)
class Settings:
    data_dir: Path
    log_dir: Path
    import_worker_enabled: bool
    auto_scan_interval_seconds: int
    retention_days: int
    max_import_workers: int
    environment: str
    ldap_enabled: bool
    ldap_host: str | None
    ldap_port: int
    ldap_use_ssl: bool
    ldap_domain: str
    ldap_base_dn: str
    ldap_connect_timeout: int

    @classmethod
    def from_env(cls) -> "Settings":
        root = Path(os.environ.get("JSW_DATA_DIR", "PO_Database")).expanduser().resolve()
        log_dir = Path(os.environ.get("JSW_LOG_DIR", str(root.parent / "logs"))).expanduser().resolve()
        return cls(
            data_dir=root,
            log_dir=log_dir,
            import_worker_enabled=os.getenv("JSW_RUN_IMPORT_WORKER", "1").lower() in {"1", "true", "yes", "on"},
            auto_scan_interval_seconds=max(60, int(os.getenv("JSW_AUTO_SCAN_INTERVAL_SECONDS", "120"))),
            retention_days=max(1, int(os.getenv("JSW_DATA_RETENTION_DAYS", "30"))),
            max_import_workers=max(1, min(4, int(os.getenv("JSW_MAX_IMPORT_WORKERS", "2")))),
            environment=os.getenv("JSW_ENVIRONMENT", "local").strip().lower(),
            ldap_enabled=os.getenv("JSW_LDAP_ENABLED", "0").lower() in {"1", "true", "yes", "on"},
            ldap_host=os.getenv("JSW_LDAP_HOST") or None,
            ldap_port=int(os.getenv("JSW_LDAP_PORT", "636")),
            ldap_use_ssl=os.getenv("JSW_LDAP_USE_SSL", "1").lower() in {"1", "true", "yes", "on"},
            ldap_domain=os.getenv("JSW_LDAP_DOMAIN", "JSW.IN").strip(),
            ldap_base_dn=os.getenv("JSW_LDAP_BASE_DN", "").strip(),
            ldap_connect_timeout=max(2, int(os.getenv("JSW_LDAP_CONNECT_TIMEOUT", "5"))),
        )

settings = Settings.from_env()
