"""Routines menu: run payroll and close month."""
from flask import Blueprint, flash, redirect, render_template, request, url_for

from . import service
from .auth import requires
from .db import all_, current_period, one

bp = Blueprint("routines", __name__, url_prefix="/routines")


@bp.route("/run", methods=["GET", "POST"])
@requires("process_payroll")
def run():
    if request.method == "POST":
        n = service.run_payroll(request.form.get("emp_from") or None, request.form.get("emp_to") or None)
        flash(f"Payroll processed for {n} employees.", "ok")
        return redirect(url_for("routines.run"))
    period = current_period()
    summary = one("SELECT COUNT(*) n, SUM(gross) gross, SUM(paye) paye, SUM(nssf) nssf, SUM(nhif) nhif, "
                  "SUM(total_deductions) ded, SUM(net_pay) net FROM payroll_results WHERE period = ?", (period,))
    rows = all_("SELECT r.*, e.first_name || ' ' || e.surname name FROM payroll_results r "
                "JOIN employees e ON e.emp_no = r.emp_no WHERE r.period = ? ORDER BY r.emp_no", (period,))
    employees = all_("SELECT emp_no, first_name, surname FROM employees WHERE terminated = 0 AND on_payroll = 1 ORDER BY emp_no")
    return render_template("routines/run.html", summary=summary, rows=rows, employees=employees)


@bp.route("/close", methods=["GET", "POST"])
@requires("close_month")
def close():
    if request.method == "POST":
        if request.form.get("confirm") != current_period():
            flash("Type the month shown to confirm.", "error")
            return redirect(url_for("routines.close"))
        try:
            nxt = service.close_month()
            flash(f"Month closed. The payroll month is now {nxt}.", "ok")
            return redirect(url_for("main.dashboard"))
        except ValueError as e:
            flash(str(e), "error")
    period = current_period()
    ran = one("SELECT COUNT(*) n FROM payroll_results WHERE period = ?", (period,))["n"]
    return render_template("routines/close.html", ran=ran)
