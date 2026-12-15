"""Import the group's staff register (an HR system export, .xlsx) into each company's staff records.

Each row goes to the company in its Company column. Someone already on a company's payroll keeps their
pay details: the import only fills in their HR details. Staff who are new to this system are added as
staff records that are not on the payroll; tick "On this company's payroll" on their record to pay them.
"""
from __future__ import annotations

import datetime as dt
from io import BytesIO
from pathlib import Path

from . import db as dbmod
from .companies import company_code_for

# HR register column -> employees column, for details the HR register owns (always refreshed)
HR_FIELDS = {
    "Title": "title", "Designation": "designation", "Division": "division", "Location": "location",
    "Cost Centre": "cost_centre", "Employment Type": "employment_type", "Contract Start Date": "contract_start",
    "Contract End Date": "contract_end", "Confirmation Date": "confirmation_date",
    "Joined Date To Group": "group_join_date", "Retire Date": "retire_date", "Email Address": "email",
    "Official Email Address": "official_email", "Religion": "religion", "Country": "country",
    "Employee Category": "emp_category", "Company": "hr_company",
}
# Personal details: filled in only where the record has none yet (payroll records are not overwritten)
PERSONAL_FIELDS = {
    "NIC Number": "id_no", "Birth Date": "date_of_birth", "Gender": "sex", "Marital Status": "marital_status",
    "Nationality": "nationality", "Passport Number": "passport_no", "Mobile Number": "mobile",
    "Telephone Number": "telephone", "Joined Date": "employment_date",
}
DATE_COLS = {"contract_start", "contract_end", "confirmation_date", "group_join_date", "retire_date",
             "date_of_birth", "employment_date", "termination_date"}


def _clean(v):
    if v is None:
        return None
    if isinstance(v, (dt.datetime, dt.date)):
        d = v.date() if isinstance(v, dt.datetime) else v
        return None if d.year <= 1900 else d.isoformat()
    s = str(v).replace("\xa0", " ").strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s or None


def _value(col, v):
    v = _clean(v)
    if v is None:
        return None
    if col == "sex":
        return {"MALE": "M", "FEMALE": "F", "M": "M", "F": "F"}.get(v.upper(), v)
    if col == "marital_status":
        return {"UNMARRIED": "Single", "SINGLE": "Single", "MARRIED": "Married", "DIVORCED": "Divorced",
                "WIDOWED": "Widowed"}.get(v.upper(), v.title())
    if col == "mobile" and v.isdigit() and len(v) == 9:
        return "0" + v
    if col in DATE_COLS and isinstance(v, str) and len(v) >= 10 and v[4] == "-":
        return v[:10]
    if col in ("designation", "division", "location") and v.isupper():
        # Title case, but keep short acronyms (IT, HR, EDMS) as they are
        return " ".join(w if len(w) <= 4 and w.isalpha() and w in ACRONYMS else w.title() for w in v.split())
    return v


ACRONYMS = {"IT", "HR", "EDMS", "MD", "CEO", "CFO", "COO", "GM", "ICT", "QA", "MDS", "DS", "TS", "BDM", "KAM", "PA"}


def read_rows(source) -> list[dict]:
    """Rows of the first sheet as {header: value}. source is a path, bytes or a file object."""
    from openpyxl import load_workbook
    if isinstance(source, (bytes, bytearray)):
        source = BytesIO(source)
    elif isinstance(source, (str, Path)):
        source = str(source)
    wb = load_workbook(source, read_only=True, data_only=True)
    ws = wb.worksheets[0]
    it = ws.iter_rows(values_only=True)
    headers = [(_clean(h) or "") for h in next(it)]
    rows = []
    for r in it:
        row = dict(zip(headers, r))
        if _clean(row.get("Employee Number")):
            rows.append(row)
    wb.close()
    if "Employee Number" not in headers or "Company" not in headers:
        raise ValueError("This file has no 'Employee Number' and 'Company' columns. Use the HR system's staff details export.")
    return rows


def import_staff(source, companies: list[dict]) -> dict:
    """Load the register into every company's database. Returns a summary for the screen and the console."""
    rows = read_rows(source)
    conns = {c["code"]: dbmod.connect(c["path"]) for c in companies}
    for conn in conns.values():
        dbmod.create_schema(conn)
    names = {c["code"]: c["name"] for c in companies}
    summary = {"rows": len(rows), "by_company": {c["code"]: {"added": 0, "updated": 0} for c in companies},
               "unknown_company": [], "paid_elsewhere": [], "status_differs": []}

    # Where each staff number already exists (it may be paid by a company other than its HR company)
    where = {}
    for code, conn in conns.items():
        for r in conn.execute("SELECT emp_no FROM employees"):
            where.setdefault(r[0], []).append(code)

    for row in rows:
        emp_no = _clean(row["Employee Number"]).replace(" ", "")
        hr_code = company_code_for(row.get("Company"))
        if hr_code not in conns:
            summary["unknown_company"].append(f"{emp_no} ({_clean(row.get('Company')) or 'no company'})")
            continue
        hr = {col: _value(col, row.get(src)) for src, col in HR_FIELDS.items() if src in row}
        hr["hr_company"] = names[hr_code]
        personal = {col: _value(col, row.get(src)) for src, col in PERSONAL_FIELDS.items() if src in row}
        address = ", ".join(dict.fromkeys(x for x in (_clean(row.get(k)) for k in ("House Number", "Street 1", "Street 2", "City")) if x))
        if address:
            personal["home_address"] = address.title()
        inactive = (_clean(row.get("HR Status")) or "").upper() == "INACTIVE"
        resign = _value("termination_date", row.get("Resign Date"))

        targets = where.get(emp_no) or []
        if targets:
            for code in targets:
                conn = conns[code]
                cur = dict(conn.execute("SELECT * FROM employees WHERE emp_no = ?", (emp_no,)).fetchone() or {})
                sets = {k: v for k, v in hr.items() if v is not None}
                sets.update({k: v for k, v in personal.items() if v is not None and not cur.get(k)})
                if sets:
                    conn.execute(f"UPDATE employees SET {', '.join(f'{k} = ?' for k in sets)} WHERE emp_no = ?",
                                 [*sets.values(), emp_no])
                summary["by_company"][code]["updated"] += 1
                if code != hr_code:
                    summary["paid_elsewhere"].append(f"{emp_no}: {names[hr_code]} in HR, paid by {names[code]}")
                if bool(cur.get("terminated")) != inactive:
                    summary["status_differs"].append(
                        f"{emp_no}: {'inactive' if inactive else 'active'} in HR, "
                        f"{'terminated' if cur.get('terminated') else 'active'} in {names[code]}")
            continue

        first = _clean(row.get("Calling Name")) or (_clean(row.get("Full Name")) or "").split(" ")[0] or emp_no
        surname = _clean(row.get("Surname")) or "-"
        etype = (hr.get("employment_type") or "").upper()
        rec = {"emp_no": emp_no, "first_name": first.title(), "middle_name": (_clean(row.get("Middle Initials")) or None),
               "surname": surname.title(), "on_payroll": 0, "terminated": 1 if inactive else 0,
               "termination_date": resign if inactive else None,
               "category": "Permanent" if etype == "PERMANENT" else "Casual/Contract",
               **{k: v for k, v in personal.items() if v is not None}, **{k: v for k, v in hr.items() if v is not None}}
        cols = list(rec)
        conns[hr_code].execute(f"INSERT INTO employees ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                               list(rec.values()))
        where[emp_no] = [hr_code]
        summary["by_company"][hr_code]["added"] += 1

    for code, conn in conns.items():
        s = summary["by_company"][code]
        conn.execute("INSERT INTO audit_log (user, action, detail) VALUES (?, 'Import staff details', ?)",
                     (summary.get("user") or "import", f"{s['added']} added, {s['updated']} updated"))
        conn.commit()
        conn.close()
    return summary
