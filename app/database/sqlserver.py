"""Production SQL Server DB-API adapter for the PR-to-PO Control Tower.

All database reads and writes use Microsoft SQL Server only.
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping
from contextlib import contextmanager
from functools import lru_cache
from urllib.parse import quote_plus


class DatabaseConfigurationError(RuntimeError):
    pass


class DatabaseError(RuntimeError):
    pass


class UniqueConstraintError(DatabaseError):
    """A write conflicted with a SQL Server unique key or index."""
    pass


_DISTINCT_AGGREGATE_SEPARATOR = "\x1f"


def _normalize_aggregate_value(value):
    """Restore DISTINCT GROUP_CONCAT values returned with a private separator.

    SQL Server STRING_AGG has no DISTINCT modifier. The translator uses an
    uncommon control-character separator for DISTINCT aggregates; deduplicate
    the returned tokens in Python while preserving first-seen order.
    """
    if not isinstance(value, str) or _DISTINCT_AGGREGATE_SEPARATOR not in value:
        return value
    seen = set()
    unique = []
    for item in value.split(_DISTINCT_AGGREGATE_SEPARATOR):
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return ",".join(unique)


class Row(Mapping):
    __slots__ = ("_names", "_values", "_index")

    def __init__(self, names, values, index=None):
        self._names = tuple(names) if not isinstance(names, tuple) else names
        self._values = tuple(_normalize_aggregate_value(v) if isinstance(v, str) and _DISTINCT_AGGREGATE_SEPARATOR in v else v for v in values)
        self._index = index if index is not None else {str(n).lower(): i for i, n in enumerate(self._names)}

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return self._values[self._index[str(key).lower()]]

    def __iter__(self):
        return iter(self._names)

    def __len__(self):
        return len(self._names)

    def keys(self):
        return self._names


class Cursor:
    def __init__(self, raw, cursor, lastrowid=None):
        self._raw, self._cursor, self.lastrowid = raw, cursor, lastrowid
        self.rowcount = cursor.rowcount
        self.description = cursor.description
        self._names = tuple(x[0] for x in cursor.description) if cursor.description else ()
        self._index = {str(n).lower(): i for i, n in enumerate(self._names)}

    def fetchone(self):
        row = self._cursor.fetchone()
        return Row(self._names, row, self._index) if row is not None else None

    def fetchall(self):
        names, idx = self._names, self._index
        return [Row(names, row, idx) for row in self._cursor.fetchall()]

    def fetchmany(self, size=None):
        rows = self._cursor.fetchmany(size) if size else self._cursor.fetchmany()
        names, idx = self._names, self._index
        return [Row(names, row, idx) for row in rows]

    def __iter__(self):
        names, idx = self._names, self._index
        for row in self._cursor:
            yield Row(names, row, idx)


def _is_duplicate_key_error(exc: BaseException) -> bool:
    """Only classify SQL Server duplicate-key errors as ignorable.

    SQLSTATE 23000 is deliberately NOT sufficient: it also covers foreign-key,
    NOT NULL and other integrity violations that must fail the transaction.
    """
    message = str(exc)
    return "2627" in message or "2601" in message


_QUERY_TIMEOUT_SECONDS = max(5, int(os.getenv("JSW_SQLSERVER_QUERY_TIMEOUT", "60")))
_FAST_EXECUTEMANY = os.getenv("JSW_SQLSERVER_FAST_EXECUTEMANY", "1").lower() in {"1", "true", "yes", "on"}


@lru_cache(maxsize=512)
def _translate_sql_cached(sql: str) -> str:
    return _translate_sql_uncached(sql)


def _translate_sql_uncached(sql: str) -> str:
    q = sql.strip()
    q = re.sub(r"^BEGIN\s+IMMEDIATE$", "BEGIN TRANSACTION", q, flags=re.I)
    # Translate the bounded SQLite temp-table patterns used for large
    # PR lookups into connection-local SQL Server #temp tables. Names are
    # allowlisted so user input can never become an identifier here.
    q = re.sub(
        r"CREATE TEMP TABLE IF NOT EXISTS\s+(requested_pr_numbers|requested_pr_creator_names|creator_lookup_prs|excluded_supply_creator_prs|inactive_supply_creator_names)",
        lambda m: f"IF OBJECT_ID(N'tempdb..#{m.group(1)}', N'U') IS NULL CREATE TABLE #{m.group(1)}",
        q,
        flags=re.I,
    )
    q = re.sub(r"(?<!#)\b(requested_pr_numbers|requested_pr_creator_names|creator_lookup_prs|excluded_supply_creator_prs|inactive_supply_creator_names)\b", r"#\1", q, flags=re.I)
    # SQLite DDL conveniences -> SQL Server DDL.
    q = re.sub(r"CREATE TABLE IF NOT EXISTS\s+(\w+)",
               lambda m: f"IF OBJECT_ID(N'{m.group(1)}', N'U') IS NULL CREATE TABLE {m.group(1)}", q, flags=re.I)
    q = re.sub(r"CREATE INDEX IF NOT EXISTS\s+(\w+)",
               lambda m: f"IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name=N'{m.group(1)}') CREATE INDEX {m.group(1)}", q, flags=re.I)
    q = re.sub(r"CREATE UNIQUE INDEX IF NOT EXISTS\s+(\w+)",
               lambda m: f"IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name=N'{m.group(1)}') CREATE UNIQUE INDEX {m.group(1)}", q, flags=re.I)
    q = re.sub(r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT", "BIGINT IDENTITY(1,1) PRIMARY KEY", q, flags=re.I)
    q = re.sub(r"INTEGER\s+PRIMARY\s+KEY", "BIGINT IDENTITY(1,1) PRIMARY KEY", q, flags=re.I)
    q = re.sub(r"TEXT\s+PRIMARY\s+KEY\s+COLLATE\s+NOCASE", "NVARCHAR(450) PRIMARY KEY", q, flags=re.I)
    q = re.sub(r"TEXT\s+PRIMARY\s+KEY", "NVARCHAR(450) PRIMARY KEY", q, flags=re.I)
    q = re.sub(r"\bTEXT\b", "NVARCHAR(450)", q, flags=re.I)
    for col in ("plant_code", "storage_location_code", "plant", "pr_number", "employee_key"):
        q = re.sub(rf"(\b{col}\s+)NVARCHAR\(450\)", rf"\1NVARCHAR(64)", q, flags=re.I)
    # Preserve unbounded JSON and descriptive payload columns.
    for col in ("config_value", "user_json", "raw_json", "description", "old_value", "new_value"):
        q = re.sub(rf"(\b{col}\s+)NVARCHAR\(450\)", rf"\1NVARCHAR(MAX)", q, flags=re.I)
    q = re.sub(r"(\bemail\s+)NVARCHAR\(450\)", r"\1NVARCHAR(320)", q, flags=re.I)
    q = re.sub(r"\bREAL\b", "FLOAT", q, flags=re.I)
    q = re.sub(r"\bINTEGER\b", "BIGINT", q, flags=re.I)
    q = re.sub(r"\s+COLLATE\s+NOCASE", "", q, flags=re.I)
    # SQL Server cannot index expressions such as LOWER(email); the target
    # collation already provides case-insensitive comparisons.
    q = re.sub(r"CREATE INDEX (\w+) ON (\w+)\(LOWER\((\w+)\)\)", r"CREATE INDEX \1 ON \2(\3)", q, flags=re.I)

    # Convert the one scalar latest-snapshot subquery as well as outer LIMITs.
    q = re.sub(
        r"\(SELECT\s+([^()]+?)\s+FROM\s+(\w+)\s+ORDER BY\s+([^()]+?)\s+LIMIT\s+(\d+)\)",
        lambda m: f"(SELECT TOP ({m.group(4)}) {m.group(1)} FROM {m.group(2)} ORDER BY {m.group(3)})",
        q, flags=re.I)
    # SQL Server TOP replaces both fixed and parameterized trailing LIMIT.
    # Keep the parameter tuple unchanged for LIMIT ? -> TOP (?) conversion.
    lim_param = re.search(r"\s+LIMIT\s+\?\s*$", q, re.I)
    if lim_param:
        q = q[:lim_param.start()]
        q = re.sub(r"^SELECT\s+", "SELECT TOP (?) ", q, count=1, flags=re.I)
    else:
        lim = re.search(r"\s+LIMIT\s+(\d+)\s*$", q, re.I)
        if lim:
            n = lim.group(1)
            q = q[:lim.start()]
            q = re.sub(r"^SELECT\s+", f"SELECT TOP ({n}) ", q, count=1, flags=re.I)

    # SQL Server does not support GROUP_CONCAT. STRING_AGG is the native equivalent.
    q = SQLServerConnection._replace_group_concat(q)

    # SQLite INSERT OR IGNORE: duplicate-key errors are ignored by execute().
    q = re.sub(r"^INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", q, flags=re.I)

    # Translate SQLite ON CONFLICT upserts into SQL Server MERGE statements.
    if re.search(r"\bON\s+CONFLICT\s*\(", q, re.I):
        q = SQLServerConnection._upsert_to_merge(q)

    # OUTPUT captures generated IDs where legacy code uses cursor.lastrowid.
    if re.match(r"^INSERT\s+INTO\s+(snapshot_runs|config_audit_log)\b", q, re.I) and "OUTPUT INSERTED.id" not in q.upper():
        q = re.sub(r"\)\s*VALUES", ") OUTPUT INSERTED.id VALUES", q, count=1, flags=re.I)
    return q


class SQLServerConnection:
    """Small DB-API compatibility surface used by the existing domain code."""
    def __init__(self, raw):
        self.raw = raw
        self.in_transaction = False

    @staticmethod
    def _split_script(script: str):
        # The project's schema scripts contain simple DDL statements only.
        return [s.strip() for s in script.split(';') if s.strip()]

    @staticmethod
    def _replace_group_concat(sql):
        token = re.compile(r"GROUP_CONCAT\s*\(", re.I)
        pos = 0
        while True:
            match = token.search(sql, pos)
            if not match:
                return sql
            open_pos = match.end() - 1
            depth, quote, i = 1, False, open_pos + 1
            while i < len(sql) and depth:
                ch = sql[i]
                if ch == "'":
                    if quote and i + 1 < len(sql) and sql[i + 1] == "'":
                        i += 2; continue
                    quote = not quote
                elif not quote:
                    if ch == "(": depth += 1
                    elif ch == ")": depth -= 1
                i += 1
            if depth:
                raise DatabaseError("Unbalanced GROUP_CONCAT expression during SQL Server conversion.")
            expression = sql[open_pos + 1:i - 1].strip()
            is_distinct = bool(re.match(r"^DISTINCT\s+", expression, flags=re.I))
            expression = re.sub(r"^DISTINCT\s+", "", expression, flags=re.I)
            # SQL Server does not support STRING_AGG(DISTINCT ...). Use a
            # private separator for DISTINCT aggregates and deduplicate the
            # returned tokens in Row, preserving the application's comma format.
            separator = "NCHAR(31)" if is_distinct else "','"
            replacement = "STRING_AGG(CONVERT(NVARCHAR(MAX), " + expression + "), " + separator + ")"
            sql = sql[:match.start()] + replacement + sql[i:]
            pos = match.start() + len(replacement)

    def _translate(self, sql, params=()):
        return _translate_sql_cached(sql), params, None

    @staticmethod
    def _upsert_to_merge(sql):
        pattern = re.compile(r"INSERT\s+INTO\s+(\w+)\s*\((.*?)\)\s*VALUES\s*\((.*?)\)\s*ON\s+CONFLICT\s*\((.*?)\)\s*DO\s+UPDATE\s+SET\s+(.*)$", re.I | re.S)
        m = pattern.match(sql.strip())
        if not m:
            raise DatabaseError("Unsupported upsert syntax; SQL Server MERGE conversion failed.")
        table, cols_s, vals_s, keys_s, updates = m.groups()
        cols = [x.strip() for x in cols_s.split(',')]
        vals = [x.strip() for x in re.split(r",(?=(?:[^']*'[^']*')*[^']*$)", vals_s)]
        keys = [x.strip() for x in keys_s.split(',')]
        if len(cols) != len(vals):
            raise DatabaseError(f"Invalid upsert values for {table}.")
        source = ', '.join(f"{v} AS {c}" for c, v in zip(cols, vals))
        on = ' AND '.join(f"target.{k}=source.{k}" for k in keys)
        upd = re.sub(r"excluded\.(\w+)", r"source.\1", updates, flags=re.I)
        upd = re.sub(r"(?<![\w.])(\w+)\s*=", r"target.\1=", upd)
        ins_cols = ', '.join(cols)
        ins_vals = ', '.join(f"source.{c}" for c in cols)
        return (f"MERGE {table} WITH (HOLDLOCK) AS target USING (SELECT {source}) AS source ON ({on}) "
                f"WHEN MATCHED THEN UPDATE SET {upd} "
                f"WHEN NOT MATCHED THEN INSERT ({ins_cols}) VALUES ({ins_vals});")

    def execute(self, sql, params=()):
        translated, params, special = self._translate(sql, params)
        if special is not None:
            class MemoryCursor:
                def __init__(self, rows): self.rows, self.i, self.rowcount, self.description = rows, 0, len(rows), [(n,) for n in (rows[0].keys() if rows else [])]
                def fetchone(self):
                    if self.i >= len(self.rows): return None
                    r=self.rows[self.i]; self.i+=1; return tuple(r[k] for k in r.keys())
                def fetchall(self):
                    r=self.rows[self.i:]; self.i=len(self.rows); return [tuple(x[k] for k in x.keys()) for x in r]
                def fetchmany(self, size=1):
                    r=self.rows[self.i:self.i+size]; self.i+=len(r); return [tuple(x[k] for k in x.keys()) for x in r]
                def __iter__(self): return iter(self.fetchall())
            names = list(special[0].keys()) if special else []
            cur = MemoryCursor(special)
            cur.description = [(n,) for n in names]
            return Cursor(self.raw, cur)
        cur = self.raw.cursor()
        try:
            try:
                cur.timeout = _QUERY_TIMEOUT_SECONDS
            except Exception:
                pass
            cur.execute(translated, tuple(params or ()))
            head = translated.lstrip().split(None, 1)[0].upper() if translated and translated.strip() else ""
            if head != "SELECT":
                self.in_transaction = True
            lastrowid = None
            if "OUTPUT INSERTED.ID" in translated.upper():
                got = cur.fetchone()
                if got is not None:
                    lastrowid = got[0]
                    # Preserve the returned identity row for consumers expecting a fetch.
                    class OneRowCursor:
                        def __init__(self, row, desc): self.row, self.desc, self.used = row, desc, False; self.description=desc; self.rowcount=1
                        def fetchone(self):
                            if self.used: return None
                            self.used=True; return self.row
                        def fetchall(self):
                            if self.used: return []
                            self.used=True; return [self.row]
                        def fetchmany(self, size=1): return self.fetchall()
                        def __iter__(self): return iter(self.fetchall())
                    cur = OneRowCursor(got, cur.description)
            return Cursor(self.raw, cur, lastrowid=lastrowid)
        except Exception as exc:
            # INSERT OR IGNORE only suppresses duplicate-key errors, never other failures.
            if re.match(r"^INSERT\s+OR\s+IGNORE", sql.strip(), re.I) and _is_duplicate_key_error(exc):
                class EmptyCursor:
                    rowcount=0; description=None
                    def fetchone(self): return None
                    def fetchall(self): return []
                    def fetchmany(self, size=1): return []
                    def __iter__(self): return iter(())
                return Cursor(self.raw, EmptyCursor())
            if _is_duplicate_key_error(exc):
                raise UniqueConstraintError("A database uniqueness constraint was violated.") from exc
            raise DatabaseError(str(exc)) from exc

    def executemany(self, sql, seq):
        if re.match(r"^INSERT\s+OR\s+IGNORE", sql.strip(), re.I):
            count = 0
            for params in seq:
                cur = self.execute(sql, params)
                count += max(0, cur.rowcount)
            class CountCursor:
                rowcount=count; description=None
                def fetchone(self): return None
                def fetchall(self): return []
            return Cursor(self.raw, CountCursor())
        cur = self.raw.cursor()
        try:
            cur.timeout = _QUERY_TIMEOUT_SECONDS
        except Exception:
            pass
        translated, _, special = self._translate(sql, ())
        if special is not None:
            raise DatabaseError("executemany is not supported for metadata statements")
        try:
            if _FAST_EXECUTEMANY:
                try:
                    cur.fast_executemany = True
                except Exception:
                    pass
            cur.executemany(translated, list(seq))
            self.in_transaction = True
            return Cursor(self.raw, cur)
        except Exception as exc:
            raise DatabaseError(str(exc)) from exc

    def columns(self, table):
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table):
            raise DatabaseError("Invalid table name for schema inspection.")
        rows = self.execute("SELECT COLUMN_NAME AS name FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME=? AND TABLE_SCHEMA=SCHEMA_NAME()", (table,)).fetchall()
        return {str(row["name"]) for row in rows}

    def execute_script(self, script):
        last = None
        for statement in self._split_script(script):
            last = self.execute(statement)
        return last

    def commit(self):
        self.raw.commit(); self.in_transaction = False

    def rollback(self):
        self.raw.rollback(); self.in_transaction = False

    def close(self):
        self.raw.close()


def _odbc_value(value):
    return "{" + str(value).replace("}", "}}") + "}"


def _connection_string():
    server = os.getenv("JSW_SQLSERVER_HOST", "").strip()
    database = os.getenv("JSW_SQLSERVER_DATABASE", "").strip()
    driver = os.getenv("JSW_SQLSERVER_DRIVER", "ODBC Driver 18 for SQL Server").strip()
    port = os.getenv("JSW_SQLSERVER_PORT", "1433").strip()
    auth = os.getenv("JSW_SQLSERVER_AUTH", "windows").strip().lower()
    if not server or not database:
        raise DatabaseConfigurationError(
            "SQL Server is selected but JSW_SQLSERVER_HOST and JSW_SQLSERVER_DATABASE are blank. "
            "Ask IT to configure the server-side .env file."
        )
    if "\\" in server and not port:
        # Named SQL Server instance (e.g. localhost\SQLEXPRESS) resolved via SQL Browser.
        server_endpoint = server
    else:
        try:
            port_number = int(port)
        except (TypeError, ValueError) as exc:
            raise DatabaseConfigurationError("JSW_SQLSERVER_PORT must be an integer between 1 and 65535.") from exc
        if not 1 <= port_number <= 65535:
            raise DatabaseConfigurationError("JSW_SQLSERVER_PORT must be an integer between 1 and 65535.")
        # ODBC SQL Server uses host,port syntax (comma, not colon).
        server_endpoint = f"{server},{port_number}"
    encrypt = os.getenv("JSW_SQLSERVER_ENCRYPT", "yes").strip().lower()
    trust_cert = os.getenv("JSW_SQLSERVER_TRUST_CERT", "no").strip().lower()
    if encrypt != "yes":
        raise DatabaseConfigurationError("SQL Server connections must use encryption (JSW_SQLSERVER_ENCRYPT=yes).")
    if trust_cert not in ("yes", "no"):
        raise DatabaseConfigurationError("JSW_SQLSERVER_TRUST_CERT must be 'yes' or 'no'.")
    parts = [
        f"DRIVER={_odbc_value(driver)}",
        f"SERVER={_odbc_value(server_endpoint)}",
        f"DATABASE={_odbc_value(database)}",
        f"TrustServerCertificate={trust_cert}",
    ]
    if auth == "windows":
        parts.append("Trusted_Connection=yes")
    elif auth == "sql":
        uid, pwd = os.getenv("JSW_SQLSERVER_USERNAME", ""), os.getenv("JSW_SQLSERVER_PASSWORD", "")
        if not uid or not pwd:
            raise DatabaseConfigurationError("SQL authentication selected but username/password are missing from the server .env.")
        parts.extend([f"UID={_odbc_value(uid)}", f"PWD={_odbc_value(pwd)}"])
    else:
        raise DatabaseConfigurationError("JSW_SQLSERVER_AUTH must be 'windows' or 'sql'.")
    parts.append("Encrypt=yes")
    return ";".join(parts) + ";"

_ENGINE = None


def _get_engine():
    global _ENGINE
    if _ENGINE is not None:
        return _ENGINE
    try:
        import pyodbc  # validates native driver binding is installed
        # SQLAlchemy owns pooling; disable pyodbc's independent process-wide pool.
        pyodbc.pooling = False
        from sqlalchemy import create_engine
    except ImportError as exc:
        raise DatabaseConfigurationError("Install pyodbc and SQLAlchemy from requirements.txt, plus the approved Microsoft ODBC Driver for SQL Server.") from exc
    connection = _connection_string()
    params = quote_plus(connection)
    _ENGINE = create_engine(
        f"mssql+pyodbc:///?odbc_connect={params}",
        pool_size=max(5, int(os.getenv("JSW_SQLSERVER_POOL_SIZE", "20"))),
        max_overflow=max(0, int(os.getenv("JSW_SQLSERVER_MAX_OVERFLOW", "20"))),
        pool_timeout=max(5, int(os.getenv("JSW_SQLSERVER_POOL_TIMEOUT", "30"))),
        pool_recycle=max(300, int(os.getenv("JSW_SQLSERVER_POOL_RECYCLE", "1800"))),
        pool_pre_ping=True,
        pool_reset_on_return="rollback",
        connect_args={"timeout": max(5, int(os.getenv("JSW_SQLSERVER_CONNECT_TIMEOUT", "10")))},
        future=True,
    )
    return _ENGINE


def connect():
    backend = os.getenv("JSW_DATABASE_BACKEND", "sqlserver").strip().lower()
    if backend != "sqlserver":
        raise DatabaseConfigurationError("JSW_DATABASE_BACKEND must be sqlserver.")
    try:
        return SQLServerConnection(_get_engine().raw_connection())
    except DatabaseConfigurationError:
        raise
    except Exception as exc:
        raise DatabaseError(f"Unable to acquire SQL Server connection: {exc}") from exc


@contextmanager
def db():
    """Yield a request-scoped database connection with commit/rollback safety."""
    conn = connect()
    try:
        yield conn
        if getattr(conn, "in_transaction", False):
            conn.commit()
    except Exception:
        if getattr(conn, "in_transaction", False):
            conn.rollback()
        raise
    finally:
        conn.close()
