"""Direct JSW AD authentication using the employee's registered email/UPN over LDAPS.

No service account is used. The employee's password is used only for the bind and
is never persisted or logged. Application roles are resolved separately.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Optional
import ssl

from ldap3 import Connection, NONE, SIMPLE, Server, Tls
from ldap3.utils.conv import escape_filter_chars
from app.core.config import settings


@dataclass
class LDAPIdentity:
    login: str
    username: str
    identities: list[str]
    display_name: Optional[str] = None
    email: Optional[str] = None
    employee_no: Optional[str] = None


class LDAPAuthenticationError(Exception):
    """AD authentication failed or the directory could not be reached."""


def _first(entry, name: str) -> Optional[str]:
    value = getattr(entry, name, None)
    if value is None:
        return None
    try:
        value = value.value
    except AttributeError:
        pass
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    return str(value).strip() if value not in (None, '') else None


def _unique(values) -> list[str]:
    seen, result = set(), []
    for value in values:
        if value:
            value = str(value).strip()
            if value and value.casefold() not in seen:
                seen.add(value.casefold())
                result.append(value)
    return result


def authenticate(email: str, password: str) -> LDAPIdentity:
    login = (email or '').strip()
    if not login or '@' not in login or any(ch.isspace() for ch in login) or not password:
        raise LDAPAuthenticationError('Enter your registered JSW AD email ID and password.')
    if not bool(settings.ldap_enabled):
        raise LDAPAuthenticationError('LDAP authentication is not configured. Contact the system administrator.')
    host = settings.ldap_host
    if not host:
        raise LDAPAuthenticationError('LDAP server configuration is incomplete.')
    if not settings.ldap_use_ssl or int(settings.ldap_port) != 636:
        raise LDAPAuthenticationError('Secure LDAPS on the IT-approved port is required; plaintext LDAP is disabled.')

    # Require a trusted server certificate. The CA bundle can be supplied by IT;
    # otherwise the operating system's configured trust store is used.
    tls = Tls(validate=ssl.CERT_REQUIRED)
    server = Server(host, port=int(settings.ldap_port), use_ssl=True, tls=tls,
                    get_info=NONE, connect_timeout=int(settings.ldap_connect_timeout))
    conn = Connection(server, user=login, password=password, authentication=SIMPLE,
                      auto_bind=False, raise_exceptions=False,
                      receive_timeout=int(settings.ldap_connect_timeout))
    try:
        try:
            conn.open()
        except Exception as exc:
            raise LDAPAuthenticationError('Unable to connect securely to the JSW directory. Check network, hostname and certificate trust.') from exc
        if not conn.bind():
            # Keep the browser response generic, but retain AD's result code and
            # short description for administrators troubleshooting the bind.
            result = conn.result or {}
            result_code = result.get('result', 'unknown')
            result_description = str(result.get('description') or 'unknown').replace('\n', ' ').strip()
            raise LDAPAuthenticationError(
                f'JSW AD email ID or password was not accepted (LDAP result {result_code}: {result_description}).'
            )

        display_name = employee_no = sam = actual_email = upn = None
        base_dn = (settings.ldap_base_dn or '').strip()
        if base_dn:
            try:
                escaped_email = escape_filter_chars(login)
                filt = f'(|(userPrincipalName={escaped_email})(mail={escaped_email}))'
                conn.search(search_base=base_dn, search_filter=filt,
                            attributes=['sAMAccountName', 'employeeID', 'mail', 'userPrincipalName', 'displayName'],
                            size_limit=2)
                # Avoid associating a login with an ambiguous directory result.
                if len(conn.entries) == 1:
                    entry = conn.entries[0]
                    display_name = _first(entry, 'displayName')
                    employee_no = _first(entry, 'employeeID')
                    sam = _first(entry, 'sAMAccountName')
                    actual_email = _first(entry, 'mail')
                    upn = _first(entry, 'userPrincipalName')
            except Exception:
                # A successful direct bind remains valid even if optional profile
                # lookup is unavailable. No role is granted by this result.
                pass

        identities = _unique([login, actual_email, upn, employee_no, sam])
        return LDAPIdentity(login=login, username=sam or login, identities=identities,
                            display_name=display_name, email=actual_email or login,
                            employee_no=employee_no)
    finally:
        try:
            conn.unbind()
        except Exception:
            pass
