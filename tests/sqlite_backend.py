"""SQLite adapter used only by unit tests; excluded from production deployment."""
import sqlite3

class TestConnection:
    def __init__(self, raw): self.raw = raw
    @property
    def in_transaction(self): return self.raw.in_transaction
    def execute(self, *args, **kwargs): return self.raw.execute(*args, **kwargs)
    def executemany(self, *args, **kwargs): return self.raw.executemany(*args, **kwargs)
    def execute_script(self, script): return self.raw.executescript(script)
    def columns(self, table): return {r[1] for r in self.raw.execute(f"PRAGMA table_info({table})")}
    def commit(self): return self.raw.commit()
    def rollback(self): return self.raw.rollback()
    def close(self): return self.raw.close()
    def __getattr__(self, name): return getattr(self.raw, name)

def connect():
    from app import legacy
    conn = sqlite3.connect(legacy.DB, timeout=60)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=60000")
    return TestConnection(conn)
