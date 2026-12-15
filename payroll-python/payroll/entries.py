"""Entries menu: constant and non-constant entries, non-cash benefits, batch entries and gratuity."""
from __future__ import annotations

import json

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import calc
from .auth import login_required, requires
from .db import all_, audit, current_period, get_db, one

bp = Blueprint("entries", __name__, url_prefix="/entries")


def _num(name, default=0.0):
    raw = request.form.get(name, "").replace(",", "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        raise ValueError(f"'{raw}' is not a number")


def _employees():
    return all_("SELECT emp_no, first_name, middle_name, surname FROM employees WHERE terminated = 0 AND on_payroll = 1 ORDER BY emp_no")


KINDS = {"constant": ("constant_entries", 1, "Constant entries"),
         "nonconstant": ("nonconstant_entries", 0, "Non-constant entries")}


@bp.route("/<kind>", methods=["GET", "POST"])
@login_required
def entries(kind):
    if kind not in KINDS:
        abort(404)
    perm, constant, title = KINDS[kind]
    if perm not in g.perms:
        abort(403)
    db = get_db()
    period = current_period()
    emp_no = request.values.get("emp_no", "")
    if request.method == "POST":
        try:
            ed_no = int(request.form["ed_no"])
            ed = one("SELECT * FROM ed_types WHERE ed_no = ?", (ed_no,))
            if not ed or not emp_no:
                raise ValueError("Choose an employee and an ED")
            amount, units, balance = _num("amount"), _num("units"), _num("balance")
            if ed["input_type"] in ("H", "R") and not units:
                raise ValueError("Enter the hours or rate for this ED")
            if ed["input_type"] == "K" and not amount:
                raise ValueError("Enter the amount")
            old = one("SELECT * FROM transactions WHERE emp_no = ? AND period = ? AND ed_no = ?",
                      (emp_no, period, ed_no))
            if old:
                db.execute("UPDATE transactions SET amount = ?, units = ?, balance = ? WHERE id = ?",
                           (amount, units, balance, old["id"]))
                audit("Edit entry", f"{ed['description']}: {old['amount']:.2f} -> {amount:.2f}", emp_no)
            else:
                db.execute("INSERT INTO transactions (emp_no, period, ed_no, amount, units, balance, constant) "
                           "VALUES (?,?,?,?,?,?,?)", (emp_no, period, ed_no, amount, units, balance, constant))
                audit("New entry", f"{ed['description']}: {amount:.2f} units {units:g} balance {balance:.2f}", emp_no)
            db.commit()
            flash("Entry saved.", "ok")
        except (ValueError, KeyError) as e:
            flash(f"Not saved: {e}", "error")
        return redirect(url_for("entries.entries", kind=kind, emp_no=emp_no))

    eds = all_("SELECT * FROM ed_types WHERE constant = ? ORDER BY ed_no", (constant,))
    sql = ("SELECT t.*, e.description ed_name, e.category, e.input_type, m.first_name || ' ' || m.surname name "
           "FROM transactions t JOIN ed_types e ON e.ed_no = t.ed_no JOIN employees m ON m.emp_no = t.emp_no "
           "WHERE t.period = ? AND t.constant = ?")
    args: list = [period, constant]
    if emp_no:
        sql += " AND t.emp_no = ?"
        args.append(emp_no)
    rows = all_(sql + " ORDER BY t.emp_no, t.ed_no", args)
    return render_template("entries/entries.html", kind=kind, title=title, eds=eds, rows=rows,
                           employees=_employees(), emp_no=emp_no)


@bp.route("/tx/<int:tx_id>/delete", methods=["POST"])
@login_required
def delete_tx(tx_id):
    t = one("SELECT t.*, e.description FROM transactions t JOIN ed_types e ON e.ed_no = t.ed_no WHERE t.id = ?",
            (tx_id,))
    if not t:
        abort(404)
    kind = "constant" if t["constant"] else "nonconstant"
    if KINDS[kind][0] not in g.perms:
        abort(403)
    db = get_db()
    db.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
    audit("Delete entry", f"{t['description']}: {t['amount']:.2f}", t["emp_no"])
    db.commit()
    flash("Entry deleted.", "ok")
    return redirect(url_for("entries.entries", kind=kind, emp_no=request.form.get("emp_no", "")))


# ---------------------------------------------------------------- non-cash benefits
@bp.route("/benefits", methods=["GET", "POST"])
@requires("benefits_entry")
def benefits():
    db = get_db()
    period = current_period()
    if request.method == "POST":
        if request.form.get("delete"):
            db.execute("DELETE FROM monthly_benefits WHERE id = ?", (int(request.form["delete"]),))
            audit("Delete benefit entry", request.form["delete"])
        else:
            try:
                emp_no, code = request.form.get("emp_no"), request.form.get("code")
                if not emp_no or not code:
                    raise ValueError("Choose an employee and a benefit")
                amount = _num("amount")
                db.execute("DELETE FROM monthly_benefits WHERE emp_no = ? AND period = ? AND code = ?",
                           (emp_no, period, code))
                db.execute("INSERT INTO monthly_benefits (emp_no, period, code, amount) VALUES (?,?,?,?)",
                           (emp_no, period, code, amount))
                audit("Benefit entry", f"{code}: {amount:.2f}", emp_no)
            except ValueError as e:
                flash(f"Not saved: {e}", "error")
                return redirect(url_for("entries.benefits"))
        db.commit()
        flash("Saved.", "ok")
        return redirect(url_for("entries.benefits"))
    rows = all_("SELECT b.*, t.description, m.first_name || ' ' || m.surname name FROM monthly_benefits b "
                "JOIN benefit_types t ON t.code = b.code JOIN employees m ON m.emp_no = b.emp_no "
                "WHERE b.period = ? ORDER BY b.emp_no", (period,))
    types = all_("SELECT * FROM benefit_types ORDER BY code")
    return render_template("entries/benefits.html", rows=rows, types=types, employees=_employees())


# ---------------------------------------------------------------- batch entries
@bp.route("/batch", methods=["GET", "POST"])
@requires("batch_entries")
def batch():
    db = get_db()
    period = current_period()
    if request.method == "POST":
        try:
            ed_no = int(request.form["ed_no"])
            ed = one("SELECT * FROM ed_types WHERE ed_no = ?", (ed_no,))
            mode = request.form.get("mode", "set")       # set | add
            amount, units = _num("amount"), _num("units")
            sql, args = "SELECT emp_no FROM employees WHERE terminated = 0 AND on_payroll = 1", []
            for col, key in (("emp_no", "emp_from"), ("emp_no", "emp_to")):
                v = request.form.get(key, "").strip()
                if v:
                    sql += f" AND {col} {'>=' if key == 'emp_from' else '<='} ?"
                    args.append(v)
            dept = request.form.get("department", "")
            if dept:
                sql += " AND department = ?"
                args.append(dept)
            emps = [r["emp_no"] for r in all_(sql, args)]
            for emp in emps:
                old = one("SELECT * FROM transactions WHERE emp_no = ? AND period = ? AND ed_no = ?",
                          (emp, period, ed_no))
                if old:
                    new_amount = old["amount"] + amount if mode == "add" else amount
                    new_units = old["units"] + units if mode == "add" else units
                    db.execute("UPDATE transactions SET amount = ?, units = ? WHERE id = ?",
                               (new_amount, new_units, old["id"]))
                else:
                    db.execute("INSERT INTO transactions (emp_no, period, ed_no, amount, units, balance, constant) "
                               "VALUES (?,?,?,?,?,0,?)", (emp, period, ed_no, amount, units, ed["constant"]))
            audit("Batch entry", f"{ed['description']} {mode} {amount:.2f} / {units:g} for {len(emps)} employees")
            db.commit()
            flash(f"{ed['description']} posted for {len(emps)} employees.", "ok")
        except (ValueError, KeyError, TypeError) as e:
            flash(f"Not processed: {e}", "error")
        return redirect(url_for("entries.batch"))
    return render_template("entries/batch.html", eds=all_("SELECT * FROM ed_types WHERE category != 'M' ORDER BY ed_no"),
                           employees=_employees(), departments=all_("SELECT * FROM departments ORDER BY code"))


# ---------------------------------------------------------------- gratuity
@bp.route("/gratuity", methods=["GET", "POST"])
@requires("gratuity")
def gratuity():
    db = get_db()
    period = current_period()
    preview = None
    form = request.form
    if request.method == "POST":
        try:
            emp_no = form.get("emp_no")
            ed_no = int(form.get("ed_no") or 0)
            amount, years = _num("amount"), int(_num("years", 1))
            if not emp_no or not ed_no or amount <= 0:
                raise ValueError("Choose the employee and lump sum type, and enter the amount")
            past = [{"taxable": _num(f"taxable_{n}"), "paye": _num(f"paye_{n}")} for n in range(1, 6)]
            bands = {}
            for r in all_("SELECT * FROM paye_rates_history ORDER BY years_back, band_from"):
                bands.setdefault(r["years_back"], []).append(dict(r))
            mprs = {r["years_back"]: r["rate"] for r in all_("SELECT * FROM mpr_history")}
            total, detail = calc.gratuity_tax(amount, years, past, bands, mprs)
            preview = dict(total=total, detail=detail, net=amount - total)
            if form.get("action") == "save":
                db.execute("INSERT INTO gratuity (emp_no, period, ed_no, amount, years, detail, total_tax, net_amount) "
                           "VALUES (?,?,?,?,?,?,?,?)",
                           (emp_no, period, ed_no, amount, years, json.dumps(detail), total, amount - total))
                old = one("SELECT id FROM transactions WHERE emp_no = ? AND period = ? AND ed_no = ?",
                          (emp_no, period, ed_no))
                if old:
                    db.execute("UPDATE transactions SET amount = amount + ? WHERE id = ?", (amount, old["id"]))
                else:
                    db.execute("INSERT INTO transactions (emp_no, period, ed_no, amount, units, balance, constant) "
                               "VALUES (?,?,?,?,0,0,0)", (emp_no, period, ed_no, amount))
                audit("Gratuity", f"{amount:.2f} over {years} years, tax {total:.2f}", emp_no)
                db.commit()
                flash("Gratuity saved. Its amount and tax go on this month's payslip.", "ok")
                return redirect(url_for("entries.gratuity"))
        except ValueError as e:
            flash(str(e), "error")
    saved = all_("SELECT g.*, m.first_name || ' ' || m.surname name FROM gratuity g "
                 "JOIN employees m ON m.emp_no = g.emp_no WHERE g.period = ?", (period,))
    return render_template("entries/gratuity.html", employees=_employees(), preview=preview, form=form,
                           eds=all_("SELECT * FROM ed_types WHERE category = 'M'"), saved=saved)


@bp.route("/gratuity/<int:gid>/delete", methods=["POST"])
@requires("gratuity")
def delete_gratuity(gid):
    db = get_db()
    gr = one("SELECT * FROM gratuity WHERE id = ?", (gid,))
    if gr:
        db.execute("UPDATE transactions SET amount = amount - ? WHERE emp_no = ? AND period = ? AND ed_no = ?",
                   (gr["amount"], gr["emp_no"], gr["period"], gr["ed_no"]))
        db.execute("DELETE FROM transactions WHERE emp_no = ? AND period = ? AND ed_no = ? AND amount <= 0",
                   (gr["emp_no"], gr["period"], gr["ed_no"]))
        db.execute("DELETE FROM gratuity WHERE id = ?", (gid,))
        audit("Delete gratuity", f"{gr['amount']:.2f}", gr["emp_no"])
        db.commit()
        flash("Gratuity removed.", "ok")
    return redirect(url_for("entries.gratuity"))
