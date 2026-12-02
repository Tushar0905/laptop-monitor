"""SQLite connection, migrations, backup."""
from __future__ import annotations
import re, sqlite3, time
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def connect(path, readonly: bool = False) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA cache_size=-8000")
    conn.execute("PRAGMA foreign_keys=OFF")
    if readonly:
        conn.execute("PRAGMA query_only=ON")
    return conn


def migrate(conn: sqlite3.Connection) -> list[str]:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations(version TEXT PRIMARY KEY, applied_at INTEGER)")
    done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    applied = []
    for f in sorted(MIGRATIONS_DIR.glob("*.sql")):
        v = f.stem
        if v in done: continue
        conn.execute("BEGIN IMMEDIATE")
        try:
            for stmt in _split(f.read_text()):
                conn.execute(stmt)
            conn.execute("INSERT INTO schema_migrations VALUES(?,?)", (v, int(time.time() * 1000)))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK"); raise
        applied.append(v)
    return applied


def _split(sql: str):
    sql = re.sub(r"--.*", "", sql)
    for s in sql.split(";"):
        if s.strip(): yield s


def open_db(path) -> sqlite3.Connection:
    c = connect(path); migrate(c); return c


def backup(conn_or_path, dest_dir: Path, keep: int = 7) -> Path:
    dest_dir = Path(dest_dir); dest_dir.mkdir(parents=True, exist_ok=True)
    src = open_db(conn_or_path) if not isinstance(conn_or_path, sqlite3.Connection) else conn_or_path
    dest = dest_dir / time.strftime("ccc-%Y%m%d-%H%M%S.sqlite3")
    n = 1
    while dest.exists():
        dest = dest_dir / time.strftime(f"ccc-%Y%m%d-%H%M%S-{n}.sqlite3"); n += 1
    out = sqlite3.connect(str(dest))
    try:
        src.backup(out)
    finally:
        out.close()
    if keep > 0:
        olds = sorted(dest_dir.glob("ccc-*.sqlite3"))
        for o in olds[:-keep]:
            o.unlink(missing_ok=True)
    return dest
