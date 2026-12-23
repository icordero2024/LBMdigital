"""Conexión a SQLite, migraciones y transacciones."""
import itertools
import sqlite3
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from . import clock, config

_sp_counter = itertools.count(1)


def normalize_text(value):
    """Minúsculas, sin tildes y con espacios simples (para búsquedas)."""
    if value is None:
        return ""
    s = unicodedata.normalize("NFKD", str(value))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(s.lower().split())


def connect(path):
    path_str = str(path)
    if path_str != ":memory:":
        Path(path_str).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path_str, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.create_function("norm", 1, normalize_text, deterministic=True)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


@contextmanager
def transaction(conn):
    """Todo o nada. Si ya hay una transacción abierta, usa un SAVEPOINT."""
    if conn.in_transaction:
        name = f"sp_{next(_sp_counter)}"
        conn.execute(f"SAVEPOINT {name}")
        try:
            yield conn
        except BaseException:
            conn.execute(f"ROLLBACK TO {name}")
            conn.execute(f"RELEASE {name}")
            raise
        else:
            conn.execute(f"RELEASE {name}")
    else:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")


def migrate(conn, migrations_dir=None):
    """Aplica las migraciones pendientes; cada una en una sola transacción."""
    mdir = Path(migrations_dir or config.MIGRATIONS_DIR)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations("
        "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    applied = {r["version"] for r in conn.execute("SELECT version FROM schema_migrations")}
    for f in sorted(mdir.glob("[0-9][0-9][0-9]_*.sql")):
        version = int(f.name[:3])
        if version in applied:
            continue
        script = (
            "BEGIN IMMEDIATE;\n"
            + f.read_text(encoding="utf-8")
            + f"\nINSERT INTO schema_migrations(version,name,applied_at) "
            f"VALUES({version},'{f.stem}','{clock.now_iso()}');\nCOMMIT;"
        )
        try:
            conn.executescript(script)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise


def open_database(path=None):
    conn = connect(path or config.db_path())
    migrate(conn)
    return conn


def schema_version(conn):
    row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
    return row["v"] or 0


def integrity_ok(conn):
    return conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
