"""The group's companies. Each company keeps its own database (staff, pay entries, payroll, settings),
like Payroll Plus kept one Payroll.mdb per company. Logins are shared: a change to users or
permissions in one company is copied to the others."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from . import db as dbmod

DEFAULT_COMPANIES = [
    {"code": "DS", "name": "MFI Document Solutions Ltd."},
    {"code": "MDS", "name": "MFI Managed Document Solutions Ltd."},
    {"code": "TS", "name": "MFI Technology Solutions Ltd."},
    {"code": "CI", "name": "Coreinfinity Solutions Ltd."},
]

# Names used for each company in HR exports (upper-cased, punctuation dropped) -> company code
ALIASES = {
    "MFI DOCUMENT SOLUTIONS LTD": "DS", "MFI DOCUMENT SOLUTIONS LIMITED": "DS", "DS": "DS",
    "MFI MANAGED DOCUMENT SOLUTIONS LTD": "MDS", "MFI MANAGED DOCUMENT SOLUTIONS LIMITED": "MDS", "MDS": "MDS",
    "MFI TECHNOLOGY SOLUTIONS LTD": "TS", "MFI TECHNOLOGY SOLUTIONS LIMITED": "TS", "TS": "TS",
    "CORE-INFINITY": "CI", "COREINFINITY": "CI", "CORE INFINITY": "CI", "COREINFINITY SOLUTIONS LTD": "CI",
    "CORE-INFINITY SOLUTIONS LTD": "CI", "CI": "CI",
}

# Setup tables a new company starts with, copied from an existing company
TEMPLATE_TABLES = [
    "settings", "paye_rates", "paye_rates_history", "mpr_history", "nhif_rates", "departments", "sections",
    "subsections", "positions", "grades", "leave_types", "districts", "ethnic_groups", "ed_types",
    "benefit_types", "pension_schemes", "bank_codes",
]
SECURITY_TABLES = ["security_categories", "users", "permissions"]


def company_code_for(name: str | None) -> str | None:
    if not name:
        return None
    key = " ".join(str(name).upper().replace(".", "").replace(",", "").split())
    return ALIASES.get(key)


def load_registry(instance: Path, folder: Path | None = None) -> list[dict]:
    """Read (or create) instance/companies.json and make sure every company has a database."""
    folder = Path(folder) if folder else instance / "companies"
    folder.mkdir(parents=True, exist_ok=True)
    reg_file = folder / "companies.json"
    if reg_file.exists():
        companies = json.loads(reg_file.read_text(encoding="utf-8"))
    else:
        companies = [dict(c, db=f"{c['code']}.sqlite") for c in DEFAULT_COMPANIES]
        reg_file.write_text(json.dumps(companies, indent=2), encoding="utf-8")
    for c in companies:
        c["path"] = str(folder / c["db"])

    # An install from before companies existed kept everything in instance/payroll.sqlite: that is TS.
    legacy = instance / "payroll.sqlite"
    ts = next((c for c in companies if c["code"] == "TS"), companies[0])
    if legacy.exists() and not Path(ts["path"]).exists():
        shutil.move(str(legacy), ts["path"])
        _rename(ts)

    existing = [c for c in companies if Path(c["path"]).exists()]
    for c in existing:
        dbmod.init_db(c["path"])
    template = next((c for c in existing if c["code"] == "TS"), existing[0] if existing else None)
    for c in companies:
        if Path(c["path"]).exists():
            continue
        if template:
            create_from_template(c, template)
        else:
            create_blank(c)
            template = c
    return companies


def _rename(c: dict):
    conn = dbmod.connect(c["path"])
    dbmod.create_schema(conn)
    conn.execute("INSERT OR IGNORE INTO company (id, name) VALUES (1, ?)", (c["name"],))
    conn.execute("UPDATE company SET name = ? WHERE id = 1", (c["name"],))
    conn.commit()
    conn.close()


def create_blank(c: dict):
    """A company with the bundled setup (current statutory rates, standard earnings and deductions,
    the default logins) and no staff."""
    seed = json.loads((dbmod.HERE / "seed" / "demo.json").read_text(encoding="utf-8"))
    for t in ("employees", "transactions", "transactions_archive", "monthly_benefits", "payroll_results", "tax_payments"):
        seed[t] = []
    seed["company"] = [{"id": 1, "name": c["name"]}]
    conn = dbmod.connect(c["path"])
    dbmod.create_schema(conn)
    dbmod.load_seed(conn, seed)
    conn.close()


def _copy_tables(conn, schema: str, tables: list[str]):
    for t in tables:
        mine = [r[1] for r in conn.execute(f"PRAGMA main.table_info({t})")]
        theirs = {r[1] for r in conn.execute(f"PRAGMA {schema}.table_info({t})")}
        cols = ",".join(c for c in mine if c in theirs)
        conn.execute(f"DELETE FROM main.{t}")
        conn.execute(f"INSERT INTO main.{t} ({cols}) SELECT {cols} FROM {schema}.{t}")


def create_from_template(c: dict, template: dict):
    """A new company with the template company's setup and logins, but none of its staff or payroll."""
    conn = dbmod.connect(c["path"])
    dbmod.create_schema(conn)
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("ATTACH DATABASE ? AS tpl", (template["path"],))
    _copy_tables(conn, "tpl", TEMPLATE_TABLES + SECURITY_TABLES)
    conn.execute("INSERT OR REPLACE INTO company (id, name) VALUES (1, ?)", (c["name"],))
    conn.commit()
    conn.execute("DETACH DATABASE tpl")
    conn.close()


def sync_security(companies: list[dict], source_path: str):
    """Copy logins, security categories and permissions from one company to all the others."""
    for c in companies:
        if os.path.abspath(c["path"]) == os.path.abspath(source_path):
            continue
        conn = dbmod.connect(c["path"])
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("ATTACH DATABASE ? AS src", (source_path,))
        _copy_tables(conn, "src", SECURITY_TABLES)
        conn.commit()
        conn.execute("DETACH DATABASE src")
        conn.close()
