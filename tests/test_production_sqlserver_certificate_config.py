import pytest

from app.core.config import validate_production_settings


def _production_settings(**overrides):
    values = {
        "JSW_ENVIRONMENT": "production",
        "JSW_DATABASE_BACKEND": "sqlserver",
        "JSW_SQLSERVER_ENCRYPT": "yes",
        "JSW_SQLSERVER_TRUST_CERT": "yes",
        "JSW_SQLSERVER_AUTH": "windows",
        "JSW_AUTH_PROVIDER": "ldap",
        "JSW_LDAP_ENABLED": "1",
        "JSW_LDAP_HOST": "ldap.example.invalid",
        "JSW_LDAP_PORT": "636",
        "JSW_LDAP_USE_SSL": "1",
        "JSW_COOKIE_SECURE": "1",
    }
    values.update(overrides)
    return values


def test_production_allows_explicit_temporary_certificate_bypass():
    validate_production_settings(_production_settings())


def test_production_sa_login_requires_explicit_opt_in():
    settings = _production_settings(
        JSW_SQLSERVER_AUTH="sql",
        JSW_SQLSERVER_USERNAME="sa",
        JSW_SQLSERVER_PASSWORD="test-only",
    )
    with pytest.raises(RuntimeError, match="JSW_SQLSERVER_ALLOW_SA=yes"):
        validate_production_settings(settings)

    settings["JSW_SQLSERVER_ALLOW_SA"] = "yes"
    validate_production_settings(settings)


def test_production_still_requires_encryption_and_valid_certificate_setting():
    with pytest.raises(RuntimeError, match="JSW_SQLSERVER_ENCRYPT must be yes"):
        validate_production_settings(_production_settings(JSW_SQLSERVER_ENCRYPT="no"))

    with pytest.raises(RuntimeError, match="JSW_SQLSERVER_TRUST_CERT must be yes or no"):
        validate_production_settings(_production_settings(JSW_SQLSERVER_TRUST_CERT="invalid"))


def test_production_public_origin_is_optional_but_validated_when_set():
    validate_production_settings(_production_settings())
    with pytest.raises(RuntimeError, match="JSW_PUBLIC_ORIGIN"):
        validate_production_settings(_production_settings(JSW_PUBLIC_ORIGIN="https://dashboard.example.invalid/login"))
