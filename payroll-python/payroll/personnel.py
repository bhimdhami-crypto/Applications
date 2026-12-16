"""Personnel menu: employment details and employee payroll details."""
from __future__ import annotations

import sqlite3

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .auth import login_required, requires
from .db import all_, audit, get_db, one

bp = Blueprint("personnel", __name__, url_prefix="/employees")

STAT_TYPES = ["Permanent", "Management", "Casual/Contract"]

# Tabs of the employee form: (tab, permission, [(column, label, type, options-key, required)])
TABS = [
    ("Personal data", "employees", [
        ("emp_no", "Staff number", "text", None, True), ("first_name", "First name", "text", None, True),
        ("middle_name", "Middle name", "text", None, False), ("surname", "Surname", "text", None, True),
        ("sex", "Sex", "select", "sex", False), ("date_of_birth", "Date of birth", "date", None, False),
        ("marital_status", "Marital status", "select", "marital", False), ("spouse", "Spouse", "text", None, False),
        ("nationality", "Nationality", "text", None, False), ("id_no", "ID number", "text", None, False),
        ("passport_no", "Passport number", "text", None, False),
        ("ethnic_group", "Ethnic group", "select", "ethnic_groups", False),
        ("district", "District", "select", "districts", False)]),
    ("Employment data", "employees", [
        ("employment_date", "Date employed", "date", None, True),
        ("category", "Statutory type", "select", "stat_types", True),
        ("department", "Department", "select", "departments", True),
        ("section", "Section", "select", "sections", False), ("subsection", "Sub-section", "select", "subsections", False),
        ("position", "Position", "select", "positions", False), ("grade", "Grade", "select", "grades", False),
        ("leave_code", "Leave type", "select", "leave_types", False), ("gl_code", "GL code", "text", None, False),
        ("pin_no", "KRA PIN", "text", None, False), ("nssf_no", "NSSF number", "text", None, False),
        ("nhif_no", "SHA / NHIF number", "text", None, False),
        ("terminated", "Terminated", "bool", None, False), ("termination_date", "Termination date", "date", None, False)]),
    ("HR details", "employees", [
        ("title", "Title", "text", None, False), ("designation", "Designation", "text", None, False),
        ("manager_no", "Reports to", "select", "managers", False),
        ("division", "Division", "text", None, False), ("location", "Location", "text", None, False),
        ("cost_centre", "Cost centre", "text", None, False), ("employment_type", "Employment type", "select", "emp_types", False),
        ("contract_start", "Contract start", "date", None, False), ("contract_end", "Contract end", "date", None, False),
        ("confirmation_date", "Confirmation date", "date", None, False),
        ("group_join_date", "Joined the group", "date", None, False), ("retire_date", "Retirement date", "date", None, False),
        ("emp_category", "Staff category", "text", None, False), ("hr_company", "Company in the HR register", "text", None, False),
        ("religion", "Religion", "text", None, False), ("country", "Country", "text", None, False)]),
    ("Other details", "employees", [
        ("email", "Personal email", "text", None, False), ("official_email", "Work email", "text", None, False),
        ("telephone", "Telephone", "text", None, False), ("mobile", "Mobile", "text", None, False),
        ("postal_address", "Postal address", "text", None, False), ("home_address", "Physical address", "text", None, False),
        ("next_of_kin", "Next of kin", "text", None, False)]),
    ("Payment details", "employee_payroll", [
        ("on_payroll", "On this company's payroll", "bool", None, False),
        ("payment_type", "Payment mode", "select", "pay_types", True),
        ("currency", "Pay currency (entries made in)", "select", "currencies", True),
        ("bank_ref", "Bank and branch", "select", "banks", False), ("bank_account", "Account number", "text", None, False),
        ("monthly_hours", "Hours a month (0 = standard)", "number", None, False),
        ("daily_rate", "Daily rate (casuals)", "number", None, False)]),
    ("Deductions and reliefs", "employee_payroll", [
        ("pays_paye", "Deduct P.A.Y.E.", "bool", None, False), ("pays_nssf", "Deduct N.S.S.F.", "bool", None, False),
        ("pays_nhif", "Deduct S.H.I.F. (N.H.I.F.)", "bool", None, False),
        ("pays_housing_levy", "Deduct housing levy", "bool", None, False), ("gets_mpr", "Monthly personal relief", "bool", None, False),
        ("pensionable", "In a pension scheme", "bool", None, False),
        ("pension_code", "Pension scheme", "select", "pensions", False), ("pension_no", "Pension number", "text", None, False),
        ("insurance_relief", "Insurance relief", "bool", None, False),
        ("annual_premiums", "Annual life insurance premiums", "number", None, False),
        ("housing_relief_type", "Housing relief", "select", "housing_relief", False),
        ("housing_relief_amt", "Housing relief amount a month", "number", None, False)]),
    ("Housing", "employee_payroll", [
        ("housed", "Housed by the company", "bool", None, False),
        ("agriculture_emp", "Agricultural employee", "bool", None, False),
        ("company_rent", "Rent paid by the company / market value", "number", None, False),
        ("employee_rent", "Rent paid by the employee", "number", None, False)]),
]


def _code_opts(table, code="code", desc="description"):
    return [(r[0], f"{r[0]} - {r[1]}") for r in all_(f"SELECT {code}, {desc} FROM {table} ORDER BY {code}")]


def _options():
    return {
        "sex": [("M", "Male"), ("F", "Female")],
        "marital": [(x, x) for x in ("Single", "Married", "Divorced", "Widowed")],
        "stat_types": [(x, x) for x in STAT_TYPES],
        "pay_types": [(x, x) for x in ("Bank", "Cash", "Cheque")],
        "currencies": [("KES", "KES"), ("USD", "USD")],
        "emp_types": [(x, x) for x in ("Permanent", "Contract", "Fixed-term contract", "Casual", "Intern")],
        "housing_relief": [("HOSP", "Home ownership savings plan"), ("OOI", "Owner-occupier interest")],
        "departments": _code_opts("departments"), "sections": _code_opts("sections"),
        "subsections": _code_opts("subsections"), "positions": _code_opts("positions"),
        "grades": _code_opts("grades"), "leave_types": _code_opts("leave_types"),
        "districts": _code_opts("districts"), "ethnic_groups": _code_opts("ethnic_groups"),
        "pensions": _code_opts("pension_schemes"),
        "managers": [(r[0], f"{r[0]} - {r[1]} {r[2]}") for r in
                     all_("SELECT emp_no, first_name, surname FROM employees WHERE terminated = 0 ORDER BY first_name, surname")],
        "banks": [(r[0], f"{r[0]} - {r[1]}, {r[2] or ''}") for r in
                  all_("SELECT bank_ref, name, branch FROM bank_codes ORDER BY name, branch")],
    }


def _can_view():
    if not ({"employees", "employee_payroll"} & g.perms):
        abort(403)


@bp.route("/")
@login_required
def index():
    _can_view()
    q = request.args.get("q", "").strip()
    show = request.args.get("show", "active")
    payroll = request.args.get("payroll", "")
    division = request.args.get("division", "")
    location = request.args.get("location", "")
    sql = ("SELECT e.*, d.description dept, p.description pos FROM employees e "
           "LEFT JOIN departments d ON d.code = e.department LEFT JOIN positions p ON p.code = e.position WHERE 1=1")
    args: list = []
    if show == "active":
        sql += " AND e.terminated = 0"
    elif show == "terminated":
        sql += " AND e.terminated = 1"
    if payroll in ("1", "0"):
        sql += " AND e.on_payroll = ?"
        args.append(int(payroll))
    if division:
        sql += " AND e.division = ?"
        args.append(division)
    if location:
        sql += " AND e.location = ?"
        args.append(location)
    if q:
        sql += (" AND (e.emp_no LIKE ? OR e.first_name LIKE ? OR e.surname LIKE ? OR e.id_no LIKE ? "
                "OR e.designation LIKE ? OR (e.first_name || ' ' || e.surname) LIKE ?)")
        args += [f"%{q}%"] * 6
    rows = all_(sql + " ORDER BY e.emp_no", args)
    divisions = [r[0] for r in all_("SELECT DISTINCT division FROM employees WHERE division IS NOT NULL ORDER BY 1")]
    locations = [r[0] for r in all_("SELECT DISTINCT location FROM employees WHERE location IS NOT NULL ORDER BY 1")]
    return render_template("personnel/index.html", rows=rows, q=q, show=show, payroll=payroll, division=division,
                           location=location, divisions=divisions, locations=locations)


@bp.route("/import", methods=["GET", "POST"])
@requires("employees")
def import_staff():
    """Upload the HR system's staff details export (.xlsx) and spread it over the group's companies."""
    from flask import current_app, session
    from .staff_import import import_staff as run_import
    summary = None
    if request.method == "POST":
        f = request.files.get("file")
        if not f or not f.filename:
            flash("Choose the staff details file (.xlsx) first.", "error")
        elif not f.filename.lower().endswith((".xlsx", ".xlsm")):
            flash("The file must be an Excel workbook (.xlsx).", "error")
        else:
            try:
                get_db().commit()
                from .db import close_db
                close_db()
                summary = run_import(f.read(), current_app.config["COMPANIES"])
                summary["user"] = session.get("user_name")
                flash(f"Imported {summary['rows']} staff records.", "ok")
            except ValueError as e:
                flash(str(e), "error")
            except Exception as e:  # a damaged or unexpected workbook
                flash(f"The file could not be read: {e}", "error")
    return render_template("personnel/import.html", summary=summary)


def _save(emp_no=None):
    db = get_db()
    vals = {}
    for _tab, perm, fields in TABS:
        if perm not in g.perms:
            continue
        for col, label, typ, _o, req in fields:
            if typ == "bool":
                vals[col] = 1 if request.form.get(col) else 0
            elif typ == "number":
                raw = request.form.get(col, "").replace(",", "").strip()
                try:
                    vals[col] = float(raw) if raw else 0.0
                except ValueError:
                    raise ValueError(f"{label}: '{raw}' is not a number")
            else:
                vals[col] = request.form.get(col, "").strip() or None
            if req and vals[col] in (None, ""):
                raise ValueError(f"{label} is required")
    if vals.get("manager_no") and vals["manager_no"] == (emp_no or vals.get("emp_no")):
        raise ValueError("Someone cannot report to themself")
    if emp_no:
        vals.pop("emp_no", None)
        db.execute(f"UPDATE employees SET {', '.join(f'{c} = ?' for c in vals)} WHERE emp_no = ?",
                   [*vals.values(), emp_no])
        audit("Edit employee", ", ".join(vals), emp_no)
        return emp_no
    cols = list(vals)
    db.execute(f"INSERT INTO employees ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(vals.values()))
    audit("Add employee", f"{vals.get('first_name')} {vals.get('surname')}", vals["emp_no"])
    return vals["emp_no"]


@bp.route("/new", methods=["GET", "POST"])
@requires("employees")
def new():
    if request.method == "POST":
        try:
            emp_no = _save()
            get_db().commit()
            flash("Employee added.", "ok")
            return redirect(url_for("personnel.edit", emp_no=emp_no))
        except sqlite3.IntegrityError:
            flash("That staff number is already in use.", "error")
        except ValueError as e:
            flash(str(e), "error")
    defaults = dict(category="Permanent", payment_type="Bank", currency="KES", pays_paye=1, pays_nssf=1, pays_nhif=1, pays_housing_levy=1, gets_mpr=1)
    defaults.update(request.form.to_dict())
    return render_template("personnel/form.html", emp=defaults, tabs=TABS, options=_options(), is_new=True)


@bp.route("/<emp_no>", methods=["GET", "POST"])
@login_required
def edit(emp_no):
    _can_view()
    emp = one("SELECT * FROM employees WHERE emp_no = ?", (emp_no,))
    if not emp:
        abort(404)
    if request.method == "POST":
        try:
            _save(emp_no)
            get_db().commit()
            flash("Saved.", "ok")
            return redirect(url_for("personnel.edit", emp_no=emp_no))
        except ValueError as e:
            flash(str(e), "error")
    history = all_("SELECT period, gross, paye, nssf, nhif, total_deductions, net_pay, closed FROM payroll_results "
                   "WHERE emp_no = ? ORDER BY period DESC LIMIT 24", (emp_no,))
    return render_template("personnel/form.html", emp=dict(emp), tabs=TABS, options=_options(), is_new=False,
                           history=history)


@bp.route("/<emp_no>/rename", methods=["POST"])
@requires("employees")
def rename(emp_no):
    new_no = request.form.get("new_emp_no", "").strip()
    db = get_db()
    if not new_no:
        flash("Enter the new staff number.", "error")
        return redirect(url_for("personnel.edit", emp_no=emp_no))
    if one("SELECT 1 FROM employees WHERE emp_no = ?", (new_no,)):
        flash("That staff number is already in use.", "error")
        return redirect(url_for("personnel.edit", emp_no=emp_no))
    db.execute("UPDATE employees SET emp_no = ? WHERE emp_no = ?", (new_no, emp_no))  # cascades to entries
    for table in ("transactions_archive", "payroll_results", "payslip_lines"):
        db.execute(f"UPDATE {table} SET emp_no = ? WHERE emp_no = ?", (new_no, emp_no))
    audit("Rename staff number", f"{emp_no} -> {new_no}", new_no)
    db.commit()
    flash(f"Staff number changed to {new_no} in every record.", "ok")
    return redirect(url_for("personnel.edit", emp_no=new_no))


@bp.route("/<emp_no>/delete", methods=["POST"])
@requires("employees")
def delete(emp_no):
    if request.form.get("confirm") != emp_no:
        flash("Type the staff number to confirm the delete.", "error")
        return redirect(url_for("personnel.edit", emp_no=emp_no))
    db = get_db()
    db.execute("DELETE FROM employees WHERE emp_no = ?", (emp_no,))
    for table in ("transactions_archive", "payroll_results", "payslip_lines"):
        db.execute(f"DELETE FROM {table} WHERE emp_no = ?", (emp_no,))
    audit("Delete employee", "and every related record", emp_no)
    db.commit()
    flash(f"Employee {emp_no} and all their records were deleted.", "ok")
    return redirect(url_for("personnel.index"))


@bp.route("/reporting", methods=["GET", "POST"])
@requires("employees")
def reporting():
    """Reporting lines: who approves whose leave and reviews whom."""
    db = get_db()
    if request.method == "POST":
        mgr = request.form.get("manager_no") or None
        picked = [e for e in request.form.getlist("emp_no") if e != mgr]
        if mgr and not one("SELECT 1 FROM employees WHERE emp_no = ?", (mgr,)):
            flash("Pick a manager from the list.", "error")
        elif picked:
            db.executemany("UPDATE employees SET manager_no = ? WHERE emp_no = ?", [(mgr, e) for e in picked])
            audit("Set reporting line", f"{len(picked)} staff -> {mgr or 'nobody'}")
            db.commit()
            flash(f"{len(picked)} staff now report to {mgr or 'nobody'}.", "ok")
        return redirect(url_for("personnel.reporting", **request.args))
    q, division, mgr = (request.args.get(k, "").strip() for k in ("q", "division", "manager"))
    sql = ("SELECT e.emp_no, e.first_name, e.surname, e.designation, e.division, e.location, e.manager_no, "
           "m.first_name || ' ' || m.surname manager FROM employees e LEFT JOIN employees m ON m.emp_no = e.manager_no "
           "WHERE e.terminated = 0")
    args: list = []
    if q:
        sql += " AND (e.emp_no LIKE ? OR e.first_name LIKE ? OR e.surname LIKE ? OR e.designation LIKE ?)"
        args += [f"%{q}%"] * 4
    if division:
        sql += " AND e.division = ?"
        args.append(division)
    if mgr == "none":
        sql += " AND e.manager_no IS NULL"
    elif mgr:
        sql += " AND e.manager_no = ?"
        args.append(mgr)
    rows = all_(sql + " ORDER BY e.division, e.first_name LIMIT 1000", args)
    staff = all_("SELECT emp_no, first_name, surname, designation FROM employees WHERE terminated = 0 ORDER BY first_name, surname")
    managers = all_("SELECT DISTINCT m.emp_no, m.first_name, m.surname FROM employees e JOIN employees m ON m.emp_no = e.manager_no "
                    "WHERE e.terminated = 0 ORDER BY m.first_name")
    divisions = [r["division"] for r in all_("SELECT DISTINCT division FROM employees WHERE division IS NOT NULL ORDER BY 1")]
    return render_template("personnel/reporting.html", rows=rows, staff=staff, managers=managers, divisions=divisions,
                           q=q, division=division, mgr=mgr)
