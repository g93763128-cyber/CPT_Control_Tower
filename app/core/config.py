"""Central, typed runtime configuration and confirmed JSW plant scope."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

BASE_DIR = Path(__file__).resolve().parents[2]

PLANT_GROUPS: dict[str, tuple[str, ...]] = {
    "Dolvi": ("1007", "1020", "1021", "9041", "9042"),
    "Anjar Gujrat": ("1029",),
    "Salav": ("1811",),
}
SUPPLY_PR_PREFIXES: tuple[str, ...] = ("160", "084")
MISSING_CREATOR_VALUE = "-"


def _env_bool(name: str, default: str = "0") -> bool:
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    log_dir: Path
    environment: str
    database_backend: str
    auth_provider: str
    public_origin: str | None
    local_test_password: str | None
    cookie_secure: bool
    ldap_enabled: bool
    ldap_host: str | None
    ldap_port: int
    ldap_use_ssl: bool
    ldap_domain: str
    ldap_base_dn: str
    ldap_connect_timeout: int

    @classmethod
    def from_env(cls) -> "Settings":
        log_dir = Path(os.environ.get("JSW_LOG_DIR", str(BASE_DIR / "logs"))).expanduser().resolve()
        environment = os.getenv("JSW_ENVIRONMENT", "local").strip().lower()
        default_auth = "ldap" if environment == "production" else "local"
        return cls(
            log_dir=log_dir,
            environment=environment,
            database_backend=os.getenv("JSW_DATABASE_BACKEND", "sqlserver").strip().lower(),
            auth_provider=os.getenv("JSW_AUTH_PROVIDER", default_auth).strip().lower(),
            public_origin=os.getenv("JSW_PUBLIC_ORIGIN", "").strip().rstrip("/") or None,
            local_test_password=os.getenv("JSW_LOCAL_TEST_PASSWORD") or None,
            cookie_secure=_env_bool("JSW_COOKIE_SECURE", "1" if environment == "production" else "0"),
            ldap_enabled=_env_bool("JSW_LDAP_ENABLED", "0"),
            ldap_host=os.getenv("JSW_LDAP_HOST") or None,
            ldap_port=int(os.getenv("JSW_LDAP_PORT", "636")),
            ldap_use_ssl=_env_bool("JSW_LDAP_USE_SSL", "1"),
            ldap_domain=os.getenv("JSW_LDAP_DOMAIN", "JSW.IN").strip(),
            ldap_base_dn=os.getenv("JSW_LDAP_BASE_DN", "").strip(),
            ldap_connect_timeout=max(2, int(os.getenv("JSW_LDAP_CONNECT_TIMEOUT", "5"))),
        )


settings = Settings.from_env()


def validate_production_settings(environ: dict[str, str] | None = None) -> None:
    """Fail closed when production would start without its required security controls."""
    values = os.environ if environ is None else environ
    if values.get("JSW_ENVIRONMENT", "local").strip().lower() != "production":
        return

    def enabled(name: str) -> bool:
        return values.get(name, "0").strip().lower() in {"1", "true", "yes", "on"}

    errors: list[str] = []
    public_origin = values.get("JSW_PUBLIC_ORIGIN", "").strip()
    if public_origin:
        try:
            parsed_origin = urlsplit(public_origin)
            if (parsed_origin.scheme.lower() != "https" or not parsed_origin.netloc or
                    parsed_origin.username or parsed_origin.password or
                    parsed_origin.path not in ("", "/") or parsed_origin.query or parsed_origin.fragment):
                errors.append("JSW_PUBLIC_ORIGIN must contain only the official HTTPS scheme, host and optional port")
        except ValueError:
            errors.append("JSW_PUBLIC_ORIGIN is not a valid URL")
    if values.get("JSW_DATABASE_BACKEND", "sqlserver").strip().lower() != "sqlserver":
        errors.append("JSW_DATABASE_BACKEND must be sqlserver")
    if values.get("JSW_SQLSERVER_ENCRYPT", "yes").strip().lower() != "yes":
        errors.append("JSW_SQLSERVER_ENCRYPT must be yes")
    trust_cert = values.get("JSW_SQLSERVER_TRUST_CERT", "no").strip().lower()
    if trust_cert not in {"yes", "no"}:
        errors.append("JSW_SQLSERVER_TRUST_CERT must be yes or no")
    sql_auth = values.get("JSW_SQLSERVER_AUTH", "windows").strip().lower()
    if sql_auth not in {"windows", "sql"}:
        errors.append("JSW_SQLSERVER_AUTH must be windows or sql")
    elif sql_auth == "sql":
        username = values.get("JSW_SQLSERVER_USERNAME", "").strip()
        if not username or not values.get("JSW_SQLSERVER_PASSWORD", ""):
            errors.append("Production SQL authentication requires a provisioned runtime identity")
        if username.casefold() == "sa" and not enabled("JSW_SQLSERVER_ALLOW_SA"):
            errors.append(
                "Production use of the SQL Server sa account requires "
                "JSW_SQLSERVER_ALLOW_SA=yes as an explicit IT-approved exception"
            )
    if values.get("JSW_AUTH_PROVIDER", "ldap").strip().lower() != "ldap":
        errors.append("JSW_AUTH_PROVIDER must be ldap in production")
    if not enabled("JSW_LDAP_ENABLED"):
        errors.append("JSW_LDAP_ENABLED must be enabled in production")
    if not values.get("JSW_LDAP_HOST", "").strip():
        errors.append("JSW_LDAP_HOST is required in production")
    if values.get("JSW_LDAP_PORT", "636").strip() != "636" or not enabled("JSW_LDAP_USE_SSL"):
        errors.append("Production directory authentication requires LDAPS on port 636")
    if not enabled("JSW_COOKIE_SECURE"):
        errors.append("JSW_COOKIE_SECURE must be enabled in production")
    if errors:
        raise RuntimeError("Invalid production configuration: " + "; ".join(errors) + ".")
