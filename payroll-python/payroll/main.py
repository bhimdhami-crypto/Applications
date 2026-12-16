"""Dashboard (the "control console" of the original)."""
from flask import Blueprint, abort, current_app, g, redirect, render_template, session, url_for

from .auth import login_required
from .db import all_, connect, current_period, one

bp = Blueprint("main", __name__)


@bp.route("/")
@login_required
def dashboard():
    if g.get("staff_only"):
        return redirect(url_for("me.home"))
    if len(current_app.config["COMPANIES"]) > 1 and "company" not in session:
        return redirect(url_for("main.choose_company"))
    period = current_period()
    stats = {
        "active": one("SELECT COUNT(*) n FROM employees WHERE terminated = 0")["n"],
        "on_payroll": one("SELECT COUNT(*) n FROM employees WHERE terminated = 0 AND on_payroll = 1")["n"],
        "terminated": one("SELECT COUNT(*) n FROM employees WHERE terminated = 1")["n"],
        "entries": one("SELECT COUNT(*) n FROM transactions WHERE period = ?", (period,))["n"],
    }
    run = one("SELECT COUNT(*) n, SUM(gross) gross, SUM(paye) paye, SUM(nssf) nssf, SUM(nhif) nhif, SUM(housing_levy) levy, "
              "SUM(total_deductions) ded, SUM(net_pay) net FROM payroll_results WHERE period = ?", (period,))
    history = all_("SELECT period, COUNT(*) n, SUM(gross) gross, SUM(paye) paye, SUM(net_pay) net "
                   "FROM payroll_results GROUP BY period ORDER BY period DESC LIMIT 12")
    by_dept = all_("SELECT COALESCE(e.division, d.description, e.department, '(none)') dept, COUNT(*) n "
                   "FROM employees e LEFT JOIN departments d ON d.code = e.department "
                   "WHERE e.terminated = 0 GROUP BY dept ORDER BY n DESC LIMIT 10")
    by_location = all_("SELECT COALESCE(location, '(not set)') loc, COUNT(*) n FROM employees "
                       "WHERE terminated = 0 GROUP BY loc ORDER BY n DESC LIMIT 8")
    contracts = all_("SELECT emp_no, first_name, surname, designation, contract_end FROM employees "
                     "WHERE terminated = 0 AND contract_end IS NOT NULL AND contract_end <= date('now', '+60 days') "
                     "ORDER BY contract_end LIMIT 8")
    recent = all_("SELECT * FROM audit_log ORDER BY id DESC LIMIT 8")
    away = all_("SELECT r.end_date, k.name kind_name, e.first_name, e.surname FROM leave_requests r "
                "JOIN leave_kinds k ON k.code = r.kind JOIN employees e ON e.emp_no = r.emp_no "
                "WHERE r.status = 'APPROVED' AND r.start_date <= date('now', 'localtime') "
                "AND r.end_date >= date('now', 'localtime') ORDER BY e.first_name LIMIT 12")
    waiting = one("SELECT COUNT(*) n FROM leave_requests WHERE status IN ('PENDING_MANAGER','PENDING_HR')")["n"]
    return render_template("dashboard.html", stats=stats, run=run, history=history, by_dept=by_dept, recent=recent,
                           by_location=by_location, contracts=contracts, away=away, waiting=waiting, today=__import__("datetime").date.today().isoformat())


def company_summary(c: dict) -> dict:
    """Headline figures for one company, read straight from its database."""
    conn = connect(c["path"])
    try:
        s = conn.execute("SELECT year, month FROM settings WHERE id = 1").fetchone()
        period = f"{s['year']}-{s['month']:02d}" if s else ""
        q = lambda sql, *a: conn.execute(sql, a).fetchone()[0] or 0  # noqa: E731
        run = conn.execute("SELECT COUNT(*) n, SUM(gross) gross, SUM(paye) paye, SUM(net_pay) net "
                           "FROM payroll_results WHERE period = ?", (period,)).fetchone()
        return {
            **c, "period": period,
            "active": q("SELECT COUNT(*) FROM employees WHERE terminated = 0"),
            "inactive": q("SELECT COUNT(*) FROM employees WHERE terminated = 1"),
            "on_payroll": q("SELECT COUNT(*) FROM employees WHERE terminated = 0 AND on_payroll = 1"),
            "permanent": q("SELECT COUNT(*) FROM employees WHERE terminated = 0 AND UPPER(employment_type) = 'PERMANENT'"),
            "contract": q("SELECT COUNT(*) FROM employees WHERE terminated = 0 AND UPPER(employment_type) LIKE '%CONTRACT%'"),
            "processed": run["n"] or 0, "gross": run["gross"] or 0, "paye": run["paye"] or 0, "net": run["net"] or 0,
            "divisions": [dict(r) for r in conn.execute(
                "SELECT COALESCE(division, '(not set)') name, COUNT(*) n FROM employees WHERE terminated = 0 "
                "GROUP BY name ORDER BY n DESC LIMIT 6")],
        }
    finally:
        conn.close()


@bp.route("/companies")
@login_required
def choose_company():
    """After sign-in: pick the company to work in. The company menu switches later."""
    if g.get("staff_only"):
        return redirect(url_for("me.home"))
    rows = [company_summary(c) for c in current_app.config["COMPANIES"]]
    return render_template("choose_company.html", rows=rows)


@bp.route("/group")
@login_required
def group():
    if "reports" not in g.perms:
        abort(403)
    rows = [company_summary(c) for c in current_app.config["COMPANIES"]]
    totals = {k: sum(r[k] for r in rows) for k in ("active", "inactive", "on_payroll", "permanent", "contract",
                                                     "processed", "gross", "paye", "net")}
    return render_template("group.html", rows=rows, totals=totals)


@bp.route("/home")
def home():
    return redirect(url_for("main.dashboard"))
