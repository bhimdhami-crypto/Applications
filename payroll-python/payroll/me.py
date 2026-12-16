"""My space: what every member of staff sees about themself, and managers about their team."""
from __future__ import annotations

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .auth import login_required
from .db import all_, audit, get_db, one

bp = Blueprint("me", __name__, url_prefix="/me")

# Contact details staff may correct themselves; everything else is changed by HR.
SELF_FIELDS = [("mobile", "Mobile"), ("telephone", "Telephone"), ("email", "Personal email"),
               ("postal_address", "Postal address"), ("home_address", "Physical address")]
NAME = "TRIM(e.first_name || ' ' || COALESCE(e.middle_name || ' ', '') || e.surname)"


def _me() -> dict:
    if not g.get("me"):
        abort(403, "This login is not linked to a staff record in this company.")
    return g.me


def _employee_view(emp_no: str) -> dict | None:
    return one(f"SELECT e.*, {NAME} name, d.description dept, p.description pos, "
               f"m.first_name || ' ' || m.surname manager_name, m.designation manager_job "
               f"FROM employees e LEFT JOIN departments d ON d.code = e.department "
               f"LEFT JOIN positions p ON p.code = e.position "
               f"LEFT JOIN employees m ON m.emp_no = e.manager_no WHERE e.emp_no = ?", (emp_no,))


@bp.route("/")
@login_required
def home():
    me = _me()
    emp = _employee_view(me["emp_no"])
    last = one("SELECT * FROM payroll_results WHERE emp_no = ? AND closed = 1 ORDER BY period DESC LIMIT 1",
               (me["emp_no"],))
    kin = one("SELECT COUNT(*) n FROM next_of_kin WHERE emp_no = ?", (me["emp_no"],))["n"]
    team = all_(f"SELECT e.emp_no, {NAME} name, e.designation FROM employees e "
                f"WHERE e.manager_no = ? AND e.terminated = 0 ORDER BY e.first_name LIMIT 6", (me["emp_no"],))
    from datetime import date
    from .leave_rules import balances
    leave = [b for b in balances(get_db(), me, date.today().year) if b["kind"]["annual"] or b["kind"]["code"] == "SICK"]
    waiting = one("SELECT COUNT(*) n FROM leave_requests WHERE status = 'PENDING_MANAGER' AND approver_no = ?",
                  (me["emp_no"],))["n"]
    upcoming = all_("SELECT r.*, k.name kind_name FROM leave_requests r JOIN leave_kinds k ON k.code = r.kind "
                    "WHERE r.emp_no = ? AND r.status IN ('PENDING_MANAGER','PENDING_HR','APPROVED') AND r.end_date >= ? "
                    "ORDER BY r.start_date LIMIT 3", (me["emp_no"], date.today().isoformat()))
    review = one("SELECT r.id, r.status, r.ack_at, c.name, c.self_due FROM reviews r JOIN review_cycles c ON c.id = r.cycle_id "
                 "WHERE r.emp_no = ? AND c.status = 'OPEN' ORDER BY c.id DESC LIMIT 1", (me["emp_no"],))
    to_rate = one("SELECT COUNT(*) n FROM reviews r JOIN review_cycles c ON c.id = r.cycle_id WHERE c.status = 'OPEN' "
                  "AND r.reviewer_no = ? AND r.status = 'MANAGER_REVIEW'", (me["emp_no"],))["n"]
    from .policies import unread_count
    att = one("SELECT * FROM attendance WHERE emp_no = ? AND day = ?", (me["emp_no"], date.today().isoformat()))
    return render_template("me/home.html", unread_policies=unread_count(me["emp_no"]), att=att, emp=emp, last=last, kin=kin, team=team, leave=leave, waiting=waiting,
                           upcoming=upcoming, review=review, to_rate=to_rate)


@bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    me = _me()
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "contact":
            vals = {k: (request.form.get(k) or "").strip() or None for k, _ in SELF_FIELDS}
            db.execute(f"UPDATE employees SET {', '.join(f'{k} = ?' for k in vals)} WHERE emp_no = ?",
                       [*vals.values(), me["emp_no"]])
            audit("Update own contact details", emp_no=me["emp_no"])
            flash("Your contact details are saved.", "ok")
        elif action == "add_kin":
            name, rel = (request.form.get("name") or "").strip(), (request.form.get("relationship") or "").strip()
            if not name or not rel:
                flash("Enter the person's name and how they are related to you.", "error")
            else:
                db.execute("INSERT INTO next_of_kin (emp_no, name, relationship, phone, email, is_emergency, "
                           "is_beneficiary) VALUES (?,?,?,?,?,?,?)",
                           (me["emp_no"], name, rel, (request.form.get("phone") or "").strip() or None,
                            (request.form.get("email") or "").strip() or None,
                            1 if request.form.get("is_emergency") else 0,
                            1 if request.form.get("is_beneficiary") else 0))
                audit("Add next of kin", name, emp_no=me["emp_no"])
                flash("Added.", "ok")
        elif action == "delete_kin":
            db.execute("DELETE FROM next_of_kin WHERE id = ? AND emp_no = ?",
                       (request.form.get("id", type=int), me["emp_no"]))
            audit("Remove next of kin", emp_no=me["emp_no"])
        db.commit()
        return redirect(url_for("me.profile"))
    return render_template("me/profile.html", emp=_employee_view(me["emp_no"]), fields=SELF_FIELDS,
                           kin=all_("SELECT * FROM next_of_kin WHERE emp_no = ? ORDER BY id", (me["emp_no"],)))


@bp.route("/payslips")
@login_required
def payslips():
    me = _me()
    rows = all_("SELECT period, gross, total_deductions, net_pay, currency, net_pay_fx FROM payroll_results "
                "WHERE emp_no = ? AND closed = 1 ORDER BY period DESC", (me["emp_no"],))
    return render_template("me/payslips.html", rows=rows)


@bp.route("/payslips/<period>")
@login_required
def payslip(period):
    me = _me()
    from .reports import _payslips
    slips = [s for s in _payslips(period, me["emp_no"], me["emp_no"], None) if s["r"]["closed"]]
    if not slips:
        abort(404)
    return render_template("me/payslip.html", slips=slips, period=period)


@bp.route("/p9a")
@login_required
def p9a():
    me = _me()
    from .reports import P9A_KEYS, p9a as build_p9a
    years = [r["y"] for r in all_("SELECT DISTINCT substr(period, 1, 4) y FROM payroll_results "
                                  "WHERE emp_no = ? AND closed = 1 ORDER BY y DESC", (me["emp_no"],))]
    year = request.args.get("year") or (years[0] if years else "")
    cards = build_p9a(year, me["emp_no"]) if year else []
    for c in cards:      # only months the payroll has closed
        c["months"] = [m for m in c["months"] if one("SELECT closed FROM payroll_results WHERE emp_no = ? "
                                                     "AND period = ?", (me["emp_no"], m["period"]))["closed"]]
        c["totals"] = {k: round(sum(m[k] for m in c["months"]), 2) for k in P9A_KEYS}
    cards = [c for c in cards if c["months"]]
    return render_template("me/p9a.html", cards=cards, years=years, year=year, p9_keys=P9A_KEYS)


@bp.route("/team")
@login_required
def team():
    me = _me()
    rows = all_(f"SELECT e.emp_no, {NAME} name, e.designation, e.location, e.official_email, e.mobile, "
                f"e.employment_date, e.employment_type, e.contract_end FROM employees e "
                f"WHERE e.manager_no = ? AND e.terminated = 0 ORDER BY e.first_name", (me["emp_no"],))
    return render_template("me/team.html", rows=rows)
