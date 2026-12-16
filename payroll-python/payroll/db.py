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


def current_company() -> dict:
    """The company this browser is working in (chosen at sign-in or with the company switcher)."""
    from flask import has_request_context, session
    companies = current_app.config["COMPANIES"]
    code = session.get("company") if has_request_context() else None
    return next((c for c in companies if c["code"] == code), companies[0])


def get_db() -> sqlite3.Connection:
    comp = current_company()
    if g.get("db_path") != comp["path"]:
        close_db()
        g.db = connect(comp["path"])
        g.db_path = comp["path"]
    return g.db


def close_db(_exc=None):
    g.pop("db_path", None)
    db = g.pop("db", None)
    if db is not None:
        db.close()


# Columns added after the first release: (table, column, definition). Older databases get them on start.
MIGRATIONS = [
    ("settings", "nssf_tier1_limit", "REAL NOT NULL DEFAULT 0"),
    ("settings", "nssf_tier2_limit", "REAL NOT NULL DEFAULT 0"),
    ("settings", "shif_rate", "REAL NOT NULL DEFAULT 0"),
    ("settings", "shif_min", "REAL NOT NULL DEFAULT 0"),
    ("settings", "housing_levy_rate", "REAL NOT NULL DEFAULT 0"),
    ("settings", "round_down", "INTEGER NOT NULL DEFAULT 1"),
    ("settings", "levy_gl", "TEXT"),
    ("ed_types", "no_levy", "INTEGER NOT NULL DEFAULT 0"),
    ("ed_types", "no_shif", "INTEGER NOT NULL DEFAULT 0"),
    ("settings", "usd_rate", "REAL NOT NULL DEFAULT 0"),
    ("employees", "currency", "TEXT NOT NULL DEFAULT 'KES'"),
    ("payroll_results", "currency", "TEXT DEFAULT 'KES'"),
    ("payroll_results", "fx_rate", "REAL DEFAULT 1"),
    ("payroll_results", "net_pay_fx", "REAL"),
    ("employees", "pays_housing_levy", "INTEGER NOT NULL DEFAULT 1"),
    ("payroll_results", "housing_levy", "REAL DEFAULT 0"),
    ("payroll_results", "nssf_tier1", "REAL DEFAULT 0"),
    ("payroll_results", "nssf_tier2", "REAL DEFAULT 0"),
    # HR details (from the group's staff register)
    ("employees", "on_payroll", "INTEGER NOT NULL DEFAULT 1"),
    ("employees", "title", "TEXT"),
    ("employees", "designation", "TEXT"),
    ("employees", "division", "TEXT"),
    ("employees", "location", "TEXT"),
    ("employees", "cost_centre", "TEXT"),
    ("employees", "employment_type", "TEXT"),
    ("employees", "contract_start", "TEXT"),
    ("employees", "contract_end", "TEXT"),
    ("employees", "confirmation_date", "TEXT"),
    ("employees", "group_join_date", "TEXT"),
    ("employees", "retire_date", "TEXT"),
    ("employees", "email", "TEXT"),
    ("employees", "official_email", "TEXT"),
    ("employees", "religion", "TEXT"),
    ("employees", "country", "TEXT"),
    ("employees", "emp_category", "TEXT"),
    ("employees", "hr_company", "TEXT"),
    # HR modules: reporting lines and staff self-service logins
    ("employees", "manager_no", "TEXT"),
    ("users", "emp_no", "TEXT"),
    ("users", "company", "TEXT"),
    ("users", "must_change", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "active", "INTEGER NOT NULL DEFAULT 1"),
]

STAFF_CATEGORY = ("ST", "Staff (self-service only)")


def create_schema(conn: sqlite3.Connection):
    conn.executescript((HERE / "schema.sql").read_text(encoding="utf-8"))
    for table, col, definition in MIGRATIONS:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {definition}")
    _ensure_security(conn)
    from .leave_rules import ensure_leave
    ensure_leave(conn)
    conn.commit()


def _ensure_security(conn: sqlite3.Connection):
    """The administrators' category gets permissions added in later releases; staff logins get their own category."""
    from .auth import ALL_PERMISSIONS
    first = conn.execute("SELECT code FROM security_categories WHERE code <> ? ORDER BY code LIMIT 1",
                         (STAFF_CATEGORY[0],)).fetchone()
    if not first:
        return
    for p in ALL_PERMISSIONS:
        conn.execute("INSERT OR IGNORE INTO permissions VALUES (?,?,1)", (first[0], p))
    conn.execute("INSERT OR IGNORE INTO security_categories (code, description) VALUES (?, ?)", STAFF_CATEGORY)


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
    _ensure_security(conn)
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
