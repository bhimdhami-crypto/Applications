"""Dashboard (the "control console" of the original)."""
from flask import Blueprint, redirect, render_template, url_for

from .auth import login_required
from .db import all_, current_period, one

bp = Blueprint("main", __name__)


@bp.route("/")
@login_required
def dashboard():
    period = current_period()
    stats = {
        "active": one("SELECT COUNT(*) n FROM employees WHERE terminated = 0")["n"],
        "terminated": one("SELECT COUNT(*) n FROM employees WHERE terminated = 1")["n"],
        "entries": one("SELECT COUNT(*) n FROM transactions WHERE period = ?", (period,))["n"],
    }
    run = one("SELECT COUNT(*) n, SUM(gross) gross, SUM(paye) paye, SUM(nssf) nssf, SUM(nhif) nhif, SUM(housing_levy) levy, "
              "SUM(total_deductions) ded, SUM(net_pay) net FROM payroll_results WHERE period = ?", (period,))
    history = all_("SELECT period, COUNT(*) n, SUM(gross) gross, SUM(paye) paye, SUM(net_pay) net "
                   "FROM payroll_results GROUP BY period ORDER BY period DESC LIMIT 12")
    by_dept = all_("SELECT COALESCE(d.description, e.department, '(none)') dept, COUNT(*) n "
                   "FROM employees e LEFT JOIN departments d ON d.code = e.department "
                   "WHERE e.terminated = 0 GROUP BY dept ORDER BY n DESC")
    recent = all_("SELECT * FROM audit_log ORDER BY id DESC LIMIT 8")
    return render_template("dashboard.html", stats=stats, run=run, history=history, by_dept=by_dept, recent=recent)


@bp.route("/home")
def home():
    return redirect(url_for("main.dashboard"))
