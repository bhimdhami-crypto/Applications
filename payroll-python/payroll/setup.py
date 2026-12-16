"""Setup menu: company, constants, statutory rates and every code table."""
from __future__ import annotations

import sqlite3

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .auth import login_required
from .db import all_, audit, get_db, one

bp = Blueprint("setup", __name__, url_prefix="/setup")


def opts(sql):
    """Options for a select field from a code table, loaded when the page is drawn."""
    return lambda: [(r[0], f"{r[0]} - {r[1]}") for r in all_(sql)]


CATEGORIES = [("E", "E - Earning"), ("D", "D - Deduction"), ("L", "L - Loan"), ("S", "S - Savings"),
              ("M", "M - Lump sum")]
INPUT_TYPES = [("K", "K - Amount"), ("H", "H - Hours x hourly rate x ratio"), ("R", "R - Rate % of basic pay")]
BASES = [(b, b) for b in ("Basic Pay", "Gross Pay", "Basic Pay + House Allowance")]

# key -> table definition. Field: (column, label, type, options)
TABLES: dict[str, dict] = {
    "departments": dict(title="Departments", perm="structure", pk="code",
                        fields=[("code", "Code", "text"), ("description", "Description", "text")]),
    "sections": dict(title="Sections", perm="structure", pk="code",
                     fields=[("code", "Code", "text"), ("description", "Description", "text"),
                             ("department", "Department", "select",
                              opts("SELECT code, description FROM departments ORDER BY code"))]),
    "subsections": dict(title="Sub-sections", perm="structure", pk="code",
                        fields=[("code", "Code", "text"), ("description", "Description", "text"),
                                ("section", "Section", "select",
                                 opts("SELECT code, description FROM sections ORDER BY code"))]),
    "positions": dict(title="Positions", perm="structure", pk="code",
                      fields=[("code", "Code", "text"), ("description", "Description", "text"),
                              ("reports_to", "Reports to", "select",
                               opts("SELECT code, description FROM positions ORDER BY code"))]),
    "grades": dict(title="Grades", perm="structure", pk="code",
                   fields=[("code", "Code", "text"), ("description", "Description", "text"),
                           ("lower_basic", "Lowest basic pay", "number"),
                           ("upper_basic", "Highest basic pay", "number")]),
    "leave_types": dict(title="Leave schemes (annual leave days and what counts)", perm="structure", pk="code",
                        fields=[("code", "Code", "text"), ("description", "Description", "text"),
                                ("days", "Days a year", "number"), ("saturday", "Saturdays count", "bool"),
                                ("sunday", "Sundays count", "bool"), ("holiday", "Public holidays count", "bool")]),
    "leave_kinds": dict(title="Leave types", perm="leave_admin", pk="code", order="sort, code",
                        list=["code", "name", "days_per_year", "half_pay_days", "count_mode", "gender",
                              "carry_over_max", "needs_hr", "paid", "active"],
                        note="Days are a year. Working-day leave skips weekends and public holidays; calendar-day leave "
                             "counts every day. Annual leave uses the days of the staff member's leave scheme (Leave "
                             "setup) when one is set, and is pro-rated in the year they join. Unpaid days, and sick "
                             "days on half pay, are taken off pay under Leave → Leave into payroll.",
                        fields=[("code", "Code", "text"), ("name", "Name", "text"),
                                ("days_per_year", "Days a year (full pay)", "number"),
                                ("half_pay_days", "Further days on half pay", "number"),
                                ("count_mode", "Counts", "select",
                                 lambda: [("working", "Working days"), ("calendar", "Calendar days")]),
                                ("gender", "Only for", "select", lambda: [("F", "Women"), ("M", "Men")]),
                                ("carry_over_max", "Most days carried to next year", "number"),
                                ("max_per_request", "Most days at a time (0 = no limit)", "number"),
                                ("document_after", "Document needed after (days, 0 = never)", "number"),
                                ("needs_hr", "HR approves after the manager", "bool"), ("paid", "Paid", "bool"),
                                ("annual", "Annual leave (pro-rated)", "bool"), ("active", "In use", "bool"),
                                ("sort", "Order", "number")]),
    "loan_products": dict(title="Loan types", perm="loans_admin", pk="code", order="sort, code",
                          list=["code", "name", "kind", "ed_no", "max_months", "max_times_gross", "max_share_net",
                                "every_months", "active"],
                          note="Each type is recovered through a payroll ED: a loan ED (category L) for loans, whose "
                               "ratio is the interest rate a year, or a deduction ED (category D) for advances and the "
                               "unaccounted part of IOUs. Add the EDs under Earnings and deductions first if needed.",
                          fields=[("code", "Code", "text"), ("name", "Name", "text"),
                                  ("kind", "Kind", "select", lambda: [("ADVANCE", "Salary advance"), ("LOAN", "Loan"),
                                                                      ("IOU", "IOU")]),
                                  ("ed_no", "Payroll ED", "select",
                                   opts("SELECT ed_no, description || ' (' || category || ')' FROM ed_types "
                                        "WHERE category IN ('L','D') ORDER BY ed_no")),
                                  ("max_months", "Most months to repay", "number"),
                                  ("max_times_gross", "Loans: most times gross pay (0 = no limit)", "number"),
                                  ("max_share_net", "Advances: most share of net pay (0.5 = half)", "number"),
                                  ("every_months", "Advances: once in how many months", "number"),
                                  ("note", "Rules shown to staff", "text"), ("active", "In use", "bool"),
                                  ("sort", "Order", "number")]),
    "districts": dict(title="Districts", perm="structure", pk="code",
                      fields=[("code", "Code", "text"), ("description", "Description", "text")]),
    "ethnic_groups": dict(title="Ethnic groups", perm="structure", pk="code",
                          fields=[("code", "Code", "text"), ("description", "Description", "text")]),
    "ed_types": dict(title="Earnings and deductions (ED setup)", perm="ed_setup", pk="ed_no", int_pk=True,
                     note="EDs 1 (Basic Pay) and 2 (House Allowance) are reserved: overtime, absence, rates and "
                          "pensions are worked out from them. For loans, Ratio is the interest rate a year.",
                     fields=[("ed_no", "ED no", "number"), ("description", "Description", "text"),
                             ("category", "Category", "select", lambda: CATEGORIES),
                             ("input_type", "Input method", "select", lambda: INPUT_TYPES),
                             ("taxable", "Taxable", "bool"), ("constant", "Constant", "bool"),
                             ("ratio", "Ratio / interest %", "number"), ("gl_code", "GL code", "text"),
                             ("no_shif", "Not in SHIF base", "bool"), ("no_levy", "Not in housing levy base", "bool")]),
    "benefit_types": dict(title="Non-cash benefits", perm="benefits", pk="code",
                          fields=[("code", "Code", "text"), ("description", "Description", "text"),
                                  ("default_amount", "Default monthly value", "number"),
                                  ("gl_code", "GL code", "text"),
                                  ("carry_forward", "Carry forward each month", "bool")]),
    "pension_schemes": dict(title="Pension schemes", perm="pensions", pk="code",
                            fields=[("code", "Code", "text"), ("description", "Description", "text"),
                                    ("emp_rate", "Employee %", "number"), ("company_rate", "Company %", "number"),
                                    ("max_employee", "Employee maximum", "number"),
                                    ("max_company", "Company maximum", "number"),
                                    ("basis", "Basis", "select", lambda: BASES)]),
    "bank_codes": dict(title="Bank codes", perm="banks", pk="bank_ref", searchable=True,
                       fields=[("bank_ref", "Bank code", "text"), ("name", "Bank", "text"),
                               ("branch", "Branch", "text"), ("address", "Address", "text"),
                               ("sfi_code", "SFI code", "text")]),
    "paye_rates": dict(title="P.A.Y.E. rates (monthly)", perm="constants", pk="id", int_pk=True, auto_pk=True,
                       order="band_from",
                       note="P.A.Y.E. bands change on Budget Day. Enter each band's lower and upper monthly limit "
                            "and its rate in percent.",
                       fields=[("band_from", "From", "number"), ("band_to", "To", "number"),
                               ("rate", "Rate %", "number")]),
    "paye_rates_history": dict(title="P.A.Y.E. rates of past years (for gratuity)", perm="constants", pk="id",
                               int_pk=True, auto_pk=True, order="years_back, band_from",
                               fields=[("years_back", "Years back (1-5)", "number"), ("band_from", "From", "number"),
                                       ("band_to", "To", "number"), ("rate", "Rate %", "number")]),
    "mpr_history": dict(title="Monthly personal relief of past years", perm="constants", pk="years_back",
                        int_pk=True, fields=[("years_back", "Years back (1-5)", "number"),
                                             ("rate", "Monthly relief", "number")]),
    "nhif_rates": dict(title="N.H.I.F. rates (old rules)", perm="constants", pk="id", int_pk=True, auto_pk=True,
                       order="band_from",
                       note="Used only when the SHIF rate in Monthly constants is 0. NHIF was replaced by SHIF on 1 October 2024.",
                       fields=[("band_from", "Gross from", "number"), ("band_to", "Gross to", "number"),
                               ("amount", "Contribution", "number")]),
    "tax_payments": dict(title="Monthly tax payments", perm="constants", pk="id", int_pk=True, auto_pk=True,
                         order="period DESC",
                         fields=[("period", "Month (YYYY-MM)", "text"), ("paid_on", "Date paid", "date"),
                                 ("cheque_no", "Cheque no", "text"), ("bank", "Bank", "text"),
                                 ("amount", "Amount", "number")]),
}


def _table(key):
    t = TABLES.get(key)
    if not t:
        abort(404)
    if t["perm"] not in g.perms:
        abort(403)
    return t


def _values(t, form):
    vals = {}
    for f in t["fields"]:
        col, typ = f[0], f[2]
        if typ == "bool":
            vals[col] = 1 if form.get(col) else 0
        elif typ == "number":
            raw = form.get(col, "").replace(",", "").strip()
            vals[col] = float(raw) if raw else 0.0
        else:
            vals[col] = form.get(col, "").strip() or None
    if t.get("int_pk") and t["pk"] in vals and vals[t["pk"]] is not None:
        vals[t["pk"]] = int(vals[t["pk"]])
    return vals


@bp.route("/<key>", methods=["GET", "POST"])
@login_required
def table(key):
    t = _table(key)
    db = get_db()
    if request.method == "POST":
        try:
            vals = _values(t, request.form)
            cols = list(vals)
            db.execute(f"INSERT INTO {key} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                       [vals[c] for c in cols])
            audit(f"Add {t['title']}", str(vals))
            db.commit()
            flash("Saved.", "ok")
        except (sqlite3.IntegrityError, ValueError) as e:
            flash(f"Not saved: {e}", "error")
        return redirect(url_for("setup.table", key=key))
    q = request.args.get("q", "").strip()
    sql, args = f"SELECT rowid AS _rowid, * FROM {key}", []
    if q and t.get("searchable"):
        sql += " WHERE " + " OR ".join(f"{f[0]} LIKE ?" for f in t["fields"])
        args = [f"%{q}%"] * len(t["fields"])
    sql += f" ORDER BY {t.get('order', t['pk'])}"
    rows = all_(sql, args)
    options = {f[0]: f[3]() for f in t["fields"] if f[2] == "select"}
    return render_template("setup/table.html", key=key, t=t, rows=rows, options=options, q=q, edit=None)


@bp.route("/<key>/<pk>/edit", methods=["GET", "POST"])
@login_required
def edit(key, pk):
    t = _table(key)
    db = get_db()
    pkv = int(pk) if t.get("int_pk") else pk
    row = one(f"SELECT * FROM {key} WHERE {t['pk']} = ?", (pkv,))
    if not row:
        abort(404)
    if request.method == "POST":
        try:
            vals = _values(t, request.form)
            sets = ", ".join(f"{c} = ?" for c in vals)
            db.execute(f"UPDATE {key} SET {sets} WHERE {t['pk']} = ?", [*vals.values(), pkv])
            audit(f"Edit {t['title']}", f"{pk}: {vals}")
            db.commit()
            flash("Saved.", "ok")
            return redirect(url_for("setup.table", key=key))
        except (sqlite3.IntegrityError, ValueError) as e:
            flash(f"Not saved: {e}", "error")
    options = {f[0]: f[3]() for f in t["fields"] if f[2] == "select"}
    return render_template("setup/table.html", key=key, t=t, rows=[], options=options, q="", edit=row)


@bp.route("/<key>/<pk>/delete", methods=["POST"])
@login_required
def delete(key, pk):
    t = _table(key)
    db = get_db()
    pkv = int(pk) if t.get("int_pk") else pk
    if key == "ed_types" and pkv in (1, 2):
        flash("Basic Pay and House Allowance are reserved and cannot be deleted.", "error")
        return redirect(url_for("setup.table", key=key))
    try:
        db.execute(f"DELETE FROM {key} WHERE {t['pk']} = ?", (pkv,))
        audit(f"Delete {t['title']}", str(pk))
        db.commit()
        flash("Deleted.", "ok")
    except sqlite3.IntegrityError:
        flash("This code is in use, so it cannot be deleted.", "error")
    return redirect(url_for("setup.table", key=key))


# ---------------------------------------------------------------- company and constants
COMPANY_FIELDS = [("name", "Company name"), ("address", "Postal address"), ("email", "Email"),
                  ("telephone", "Telephone"), ("mobile", "Mobile"), ("fax", "Fax"), ("business", "Business"),
                  ("pin", "KRA PIN"), ("nssf_no", "NSSF employer no"), ("nhif_no", "NHIF employer no")]

CONSTANT_FIELDS = [
    ("Statutory", [("nssf_rate", "NSSF rate % (employee; employer matches)"),
                   ("nssf_tier1_limit", "NSSF Tier I limit (lower earnings limit)"),
                   ("nssf_tier2_limit", "NSSF Tier II limit (upper earnings limit; 0 = old flat NSSF)"),
                   ("max_nssf", "Old flat NSSF: maximum a month"),
                   ("shif_rate", "SHIF % of gross (0 = use the old NHIF table)"), ("shif_min", "SHIF minimum a month"),
                   ("housing_levy_rate", "Housing levy % of gross (employer matches)"),
                   ("round_down", "Round taxable pay and tax down to the shilling (1 = yes, old method)"),
                   ("mpr", "Monthly personal relief"), ("pension_perc", "Pension relief limit, % of gross"),
                   ("max_pension", "Pension relief limit, amount"), ("std_loan_int", "Prescribed loan interest % a year"),
                   ("max_hosp", "HOSP maximum a month"), ("max_ooi", "Owner-occupier interest maximum a month"),
                   ("insurance_rate", "Insurance relief % of premiums"), ("max_insurance", "Insurance relief maximum a month")]),
    ("Currency", [("usd_rate", "USD rate (KES per US dollar) for staff paid in USD")]),
    ("Working time", [("monthly_hrs", "Standard hours a month"), ("daily_casual_hrs", "Casual hours a day")]),
    ("General ledger codes", [("paye_gl", "PAYE"), ("nssf_gl", "NSSF"), ("nhif_gl", "SHIF / NHIF"), ("levy_gl", "Housing levy"),
                              ("pension_gl", "Pension"),
                              ("gross_gl", "Gross pay"), ("house_gl", "Housing"), ("net_gl", "Net pay"),
                              ("overdrawn_gl", "Overdrawn")]),
]


@bp.route("/company", methods=["GET", "POST"])
@login_required
def company():
    if "company" not in g.perms:
        abort(403)
    db = get_db()
    if request.method == "POST":
        vals = {k: request.form.get(k, "").strip() or None for k, _ in COMPANY_FIELDS}
        vals["name"] = vals["name"] or "My Company"
        db.execute(f"UPDATE company SET {', '.join(f'{k} = ?' for k in vals)} WHERE id = 1", list(vals.values()))
        audit("Edit company details")
        db.commit()
        flash("Company details saved.", "ok")
        return redirect(url_for("setup.company"))
    return render_template("setup/company.html", row=one("SELECT * FROM company WHERE id = 1"),
                           fields=COMPANY_FIELDS)


@bp.route("/constants", methods=["GET", "POST"])
@login_required
def constants():
    if "constants" not in g.perms:
        abort(403)
    db = get_db()
    if request.method == "POST":
        vals = {}
        for group, fields in CONSTANT_FIELDS:
            for k, _ in fields:
                raw = request.form.get(k, "").replace(",", "").strip()
                if group == "General ledger codes":
                    vals[k] = raw or None
                else:
                    try:
                        vals[k] = float(raw or 0)
                    except ValueError:
                        flash(f"{k}: '{raw}' is not a number.", "error")
                        return redirect(url_for("setup.constants"))
        db.execute(f"UPDATE settings SET {', '.join(f'{k} = ?' for k in vals)} WHERE id = 1", list(vals.values()))
        audit("Edit monthly constants")
        db.commit()
        flash("Constants saved.", "ok")
        return redirect(url_for("setup.constants"))
    from . import rates
    return render_template("setup/constants.html", row=one("SELECT * FROM settings WHERE id = 1"),
                           groups=CONSTANT_FIELDS, rates_as_of=rates.AS_OF)


@bp.route("/constants/load-current", methods=["POST"])
@login_required
def load_current_rates():
    if "constants" not in g.perms:
        abort(403)
    from . import rates
    db = get_db()
    rates.apply(db)
    audit("Load current Kenyan rates", rates.AS_OF)
    db.commit()
    flash(f"Loaded the Kenyan statutory rates as of {rates.AS_OF}: P.A.Y.E. bands, reliefs, SHIF, housing levy "
          "and NSSF tiers. Re-run the payroll to apply them.", "ok")
    return redirect(url_for("setup.constants"))
