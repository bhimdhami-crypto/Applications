"""SQLite access: one connection per request, schema creation and seeding."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from flask import current_app, g

HERE = Path(__file__).parent

# Tables in the order they are seeded (parents before children).
SEED_ORDER = [
    "company", "settings", "paye_rates", "paye_rates_history", "mpr_history", "nhif_rates",
    "departments", "sections", "subsections", "positions", "grades", "leave_types", "districts",
    "ethnic_groups", "ed_types", "benefit_types", "pension_schemes", "bank_codes",
    "security_categories", "users", "permissions", "employees", "transactions",
    "transactions_archive", "monthly_benefits", "payroll_results", "tax_payments",
]


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def create_schema(conn: sqlite3.Connection):
    conn.executescript((HERE / "schema.sql").read_text(encoding="utf-8"))


def load_seed(conn: sqlite3.Connection, data: dict[str, list[dict]]):
    """Replace every seeded table with the rows in data."""
    from .auth import ALL_PERMISSIONS

    conn.execute("PRAGMA foreign_keys = OFF")
    for table in reversed(SEED_ORDER):
        conn.execute(f"DELETE FROM {table}")
    for table in SEED_ORDER:
        for row in data.get(table, []):
            cols = list(row.keys())
            conn.execute(
                f"INSERT OR REPLACE INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                [row[c] for c in cols],
            )
    # The first security category is the administrators': it always has every permission.
    first = conn.execute("SELECT code FROM security_categories ORDER BY code LIMIT 1").fetchone()
    if first:
        for p in ALL_PERMISSIONS:
            conn.execute("INSERT OR REPLACE INTO permissions VALUES (?,?,1)", (first["code"], p))
    conn.execute("PRAGMA foreign_keys = ON")
    conn.commit()


def init_db(path: str, seed_file: str | None = None, mdb_file: str | None = None, reset: bool = False):
    """Create the database if needed. Seeds it from an .mdb, a JSON seed, or the bundled demo data."""
    p = Path(path)
    if reset and p.exists():
        p.unlink()
    fresh = not p.exists()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(str(p))
    create_schema(conn)
    if mdb_file:
        from .mdb_import import convert, read_mdb
        load_seed(conn, convert(read_mdb(mdb_file)))
    elif fresh or seed_file:
        seed = Path(seed_file) if seed_file else HERE / "seed" / "demo.json"
        load_seed(conn, json.loads(seed.read_text(encoding="utf-8")))
    conn.close()


# ---------------------------------------------------------------- small helpers
def one(sql, args=()):
    return get_db().execute(sql, args).fetchone()


def all_(sql, args=()):
    return get_db().execute(sql, args).fetchall()


def settings():
    return one("SELECT * FROM settings WHERE id = 1")


def current_period() -> str:
    s = settings()
    return f"{s['year']}-{s['month']:02d}"


def audit(action: str, detail: str = "", emp_no: str | None = None):
    from flask import session
    get_db().execute("INSERT INTO audit_log (user, action, emp_no, detail) VALUES (?,?,?,?)",
                     (session.get("user_name"), action, emp_no, detail))
