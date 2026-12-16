"""Salary advances, staff loans and IOUs: staff ask, their manager then HR approve, and the payroll recovers them.

A loan goes into the payroll as a constant entry on its loan ED (category L): the balance is the amount lent and
the amount is the monthly repayment; the payroll adds interest at the ED's rate and stops when the balance is paid.
An advance goes in as a one-off deduction in the next payroll month. An IOU is cash for work spending, settled with
receipts; any part not accounted for is taken off pay the same way as an advance.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for

from .auth import login_required, requires
from .db import all_, audit, current_period, get_db, one

bp = Blueprint("loans", __name__, url_prefix="/loans")

NAME = "TRIM(e.first_name || ' ' || COALESCE(e.middle_name || ' ', '') || e.surname)"
STATUS = {"PENDING_MANAGER": "Waiting for manager", "PENDING_HR": "Waiting for HR", "APPROVED": "Approved",
          "RUNNING": "In the payroll", "SETTLING": "Receipts sent", "CLOSED": "Closed", "DECLINED": "Declined",
          "CANCELLED": "Cancelled"}
PENDING = ("PENDING_MANAGER", "PENDING_HR")
IOU_DAYS = 14
TAKE_HOME_SHARE = 1 / 3      # take-home pay may not fall below a third of gross pay


@bp.app_template_filter("loan_status")
def loan_status(code):
    return STATUS.get(code, code)


def _admin() -> bool:
    return "loans_admin" in g.perms


def _who() -> str:
    me = g.get("me")
    return f"{me['first_name']} {me['surname']}".title() if me else (session.get("user_name") or "")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def pay_of(emp_no: str) -> dict:
    """Gross and net of the staff member's latest payroll, and what loans already take each month."""
    last = one("SELECT gross, net_pay FROM payroll_results WHERE emp_no = ? ORDER BY period DESC LIMIT 1", (emp_no,))
    running = one("SELECT COALESCE(SUM(instalment), 0) s FROM loan_requests WHERE emp_no = ? AND status IN "
                  "('APPROVED', 'RUNNING')", (emp_no,))["s"]
    return {"gross": last["gross"] if last else None, "net": last["net_pay"] if last else None, "committed": running}


def check(emp, product, amount: float, months: int, needed_on=None, settle_by=None, ignore_limits=False):
    """Work out the monthly repayment and check the request. Returns (instalment, months, problems)."""
    problems: list[str] = []
    if amount <= 0:
        problems.append("Enter the amount.")
    kind = product["kind"]
    months = 1 if kind != "LOAN" else max(1, months or 1)
    if kind == "LOAN" and months > product["max_months"]:
        problems.append(f"{product['name']} is repaid over at most {product['max_months']} months.")
    instalment = float(math.ceil(amount / months)) if amount > 0 else 0.0
    if kind == "IOU":
        n = needed_on or date.today().isoformat()
        if settle_by and settle_by < n:
            problems.append("The settlement date is before the date the money is needed.")
        if settle_by and settle_by > (date.fromisoformat(n) + timedelta(days=IOU_DAYS)).isoformat():
            problems.append(f"An IOU must be settled with receipts within {IOU_DAYS} days of the date needed.")
        return 0.0, 1, problems
    if emp["terminated"]:
        problems.append("Advances and loans are not available to staff who have left.")
    pay = pay_of(emp["emp_no"])
    if pay["gross"] is None:
        problems.append("There is no payroll for this staff member yet, so the limits cannot be worked out.")
        return instalment, months, problems
    if not ignore_limits:
        if kind == "ADVANCE":
            if product["max_share_net"] and amount > pay["net"] * product["max_share_net"]:
                problems.append(f"An advance can be at most {product['max_share_net']:.0%} of net pay "
                                f"({pay['net'] * product['max_share_net']:,.2f}).")
            if product["every_months"]:
                since = (date.today() - timedelta(days=30 * product["every_months"])).isoformat()
                if one("SELECT 1 FROM loan_requests WHERE emp_no = ? AND product = ? AND status NOT IN "
                       "('DECLINED', 'CANCELLED') AND created_at >= ?", (emp["emp_no"], product["code"], since)):
                    problems.append(f"Only one advance in any {product['every_months']} months.")
        if kind == "LOAN" and product["max_times_gross"] and amount > pay["gross"] * product["max_times_gross"]:
            problems.append(f"{product['name']} can be at most {product['max_times_gross']:g} times monthly gross pay "
                            f"({pay['gross'] * product['max_times_gross']:,.2f}).")
        take_home = pay["net"] - pay["committed"] - instalment
        if take_home < pay["gross"] * TAKE_HOME_SHARE:
            problems.append(f"This would leave take-home pay of {take_home:,.2f}, below a third of gross pay "
                            f"({pay['gross'] * TAKE_HOME_SHARE:,.2f}). Ask for less"
                            + (" or repay over more months." if kind == "LOAN" else "."))
    return instalment, months, problems


def _request(rid):
    r = one(f"SELECT l.*, p.name product_name, p.kind, p.ed_no, {NAME} name, e.designation, "
            f"a.first_name || ' ' || a.surname approver_name FROM loan_requests l JOIN loan_products p ON p.code = l.product "
            f"JOIN employees e ON e.emp_no = l.emp_no LEFT JOIN employees a ON a.emp_no = l.approver_no WHERE l.id = ?", (rid,))
    if not r:
        abort(404)
    return r


def post_to_payroll(r, amount=None) -> str | None:
    """Put an approved advance or loan (or an IOU's unaccounted balance) into the current payroll month.
    Returns an error, or None when posted."""
    db = get_db()
    ed = one("SELECT * FROM ed_types WHERE ed_no = ?", (r["ed_no"],)) if r["ed_no"] else None
    if not ed:
        return f"Choose the payroll ED for {r['product_name']} under Loan types first."
    period = current_period()
    loan = r["kind"] == "LOAN"
    if loan and ed["category"] != "L":
        return f"ED {ed['ed_no']} is not a loan ED (category L)."
    if not loan and ed["category"] != "D":
        return f"ED {ed['ed_no']} is not a deduction ED (category D)."
    value = r["amount"] if amount is None else amount
    old = one("SELECT * FROM transactions WHERE emp_no = ? AND period = ? AND ed_no = ?", (r["emp_no"], period, ed["ed_no"]))
    if loan:     # a second loan on the same ED tops up the running one
        if old:
            db.execute("UPDATE transactions SET amount = amount + ?, balance = balance + ?, constant = 1 WHERE id = ?",
                       (r["instalment"], value, old["id"]))
        else:
            db.execute("INSERT INTO transactions (emp_no, period, ed_no, amount, units, balance, constant) "
                       "VALUES (?,?,?,?,0,?,1)", (r["emp_no"], period, ed["ed_no"], r["instalment"], value))
    else:
        if old:
            db.execute("UPDATE transactions SET amount = amount + ? WHERE id = ?", (value, old["id"]))
        else:
            db.execute("INSERT INTO transactions (emp_no, period, ed_no, amount, units, balance, constant) "
                       "VALUES (?,?,?,?,0,0,0)", (r["emp_no"], period, ed["ed_no"], value))
    db.execute("UPDATE loan_requests SET status = ?, posted_period = ?, posted_ed = ? WHERE id = ?",
               ("RUNNING" if loan else "CLOSED", period, ed["ed_no"], r["id"]))
    audit("Post to payroll", f"{r['product_name']} {value:,.2f} on ED {ed['ed_no']} from {period}", emp_no=r["emp_no"])
    return None


# ------------------------------------------------------------------ staff
@bp.route("/", methods=["GET", "POST"])
@login_required
def mine():
    me = g.get("me")
    if not me:
        if _admin():
            return redirect(url_for("loans.requests"))
        abort(403, "This login is not linked to a staff record in this company.")
    db = get_db()
    products = all_("SELECT * FROM loan_products WHERE active = 1 ORDER BY sort, code")
    if request.method == "POST":
        action = request.form.get("action")
        if action == "apply":
            p = one("SELECT * FROM loan_products WHERE code = ? AND active = 1", (request.form.get("product"),))
            if not p:
                abort(400)
            amount = request.form.get("amount", type=float) or 0
            needed, settle = request.form.get("needed_on") or None, request.form.get("settle_by") or None
            if p["kind"] == "IOU":
                needed = needed or date.today().isoformat()
                settle = settle or (date.fromisoformat(needed) + timedelta(days=IOU_DAYS)).isoformat()
            inst, months, problems = check(me, p, amount, request.form.get("months", type=int) or 1, needed, settle)
            purpose = (request.form.get("purpose") or "").strip()
            if not purpose:
                problems.append("Say what the money is for.")
            if problems:
                for pr in problems:
                    flash(pr, "error")
                return redirect(url_for("loans.mine"))
            mgr = me["manager_no"] if me["manager_no"] and one("SELECT 1 FROM employees WHERE emp_no = ? AND terminated = 0",
                                                              (me["manager_no"],)) else None
            db.execute("INSERT INTO loan_requests (emp_no, product, amount, months, instalment, purpose, guarantor, "
                       "needed_on, settle_by, status, approver_no, created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (me["emp_no"], p["code"], amount, months, inst, purpose,
                        (request.form.get("guarantor") or "").strip() or None, needed, settle,
                        "PENDING_MANAGER" if mgr else "PENDING_HR", mgr, _who()))
            audit("Ask for " + p["name"].lower(), f"{amount:,.2f} over {months} month(s)", emp_no=me["emp_no"])
            flash(f"Your request is sent to {'your manager' if mgr else 'HR'}.", "ok")
        elif action == "cancel":
            r = _request(request.form.get("id", type=int))
            if r["emp_no"] != me["emp_no"] or r["status"] not in PENDING:
                abort(403)
            db.execute("UPDATE loan_requests SET status = 'CANCELLED' WHERE id = ?", (r["id"],))
            audit("Cancel request", r["product_name"], emp_no=me["emp_no"])
        elif action == "settle":
            r = _request(request.form.get("id", type=int))
            if r["emp_no"] != me["emp_no"] or r["kind"] != "IOU" or r["status"] != "APPROVED":
                abort(403)
            spent = request.form.get("spent", type=float) or 0
            returned = request.form.get("returned", type=float) or 0
            if spent < 0 or returned < 0 or spent + returned > r["amount"] + 0.005:
                flash("Spent and returned cannot add up to more than the IOU.", "error")
            else:
                from .hr import save_document
                f = request.files.get("file")
                if f and f.filename:
                    save_document(me["emp_no"], f, "Other", title=f"Receipts for IOU {r['id']}")
                db.execute("UPDATE loan_requests SET status = 'SETTLING', spent = ?, returned = ? WHERE id = ?",
                           (spent, returned, r["id"]))
                audit("Settle IOU", f"spent {spent:,.2f}, returned {returned:,.2f}", emp_no=me["emp_no"])
                flash("Sent to HR to check.", "ok")
        db.commit()
        return redirect(url_for("loans.mine"))
    rows = all_("SELECT l.*, p.name product_name, p.kind FROM loan_requests l JOIN loan_products p ON p.code = l.product "
                "WHERE l.emp_no = ? ORDER BY l.id DESC", (me["emp_no"],))
    balances = {r["ed_no"]: r["balance"] for r in all_(
        "SELECT ed_no, balance FROM transactions WHERE emp_no = ? AND period = ?", (me["emp_no"], current_period()))}
    return render_template("loans/mine.html", rows=rows, products=products, pay=pay_of(me["emp_no"]),
                           balances=balances, today=date.today().isoformat(), iou_days=IOU_DAYS)


@bp.route("/quote")
@login_required
def quote():
    emp = (one("SELECT * FROM employees WHERE emp_no = ?", (request.args.get("emp_no"),))
           if _admin() and request.args.get("emp_no") else g.get("me"))
    p = one("SELECT * FROM loan_products WHERE code = ?", (request.args.get("product"),))
    if not emp or not p:
        return {"ok": False}
    inst, months, problems = check(emp, p, request.args.get("amount", type=float) or 0,
                                   request.args.get("months", type=int) or 1)
    return {"ok": not problems, "instalment": inst, "months": months, "problems": problems}


# ------------------------------------------------------------------ approvals
def _decide(r, approve: bool, note: str | None):
    db = get_db()
    me = g.get("me")
    is_manager = r["status"] == "PENDING_MANAGER" and me and me["emp_no"] == r["approver_no"]
    if r["status"] not in PENDING or not (is_manager or _admin()):
        abort(403)
    if is_manager:
        nxt = "PENDING_HR" if approve else "DECLINED"
        db.execute("UPDATE loan_requests SET status = ?, manager_by = ?, manager_at = ?, manager_note = ? WHERE id = ?",
                   (nxt, _who(), _now(), note, r["id"]))
    else:
        nxt = "APPROVED" if approve else "DECLINED"
        db.execute("UPDATE loan_requests SET status = ?, hr_by = ?, hr_at = ?, hr_note = ? WHERE id = ?",
                   (nxt, _who(), _now(), note, r["id"]))
    audit("Approve " if approve else "Decline ", f"{r['product_name']} {r['amount']:,.2f}", emp_no=r["emp_no"])
    if nxt == "APPROVED" and r["kind"] != "IOU" and r["ed_no"]:
        err = post_to_payroll(_request(r["id"]))
        if err:
            flash(err, "error")
    return nxt


@bp.route("/approvals", methods=["GET", "POST"])
@login_required
def approvals():
    me = g.get("me")
    if not me and not _admin():
        abort(403)
    if request.method == "POST":
        r = _request(request.form.get("id", type=int))
        approve = request.form.get("action") == "approve"
        note = (request.form.get("note") or "").strip() or None
        if not approve and not note:
            flash("Say why the request is declined.", "error")
        else:
            nxt = _decide(r, approve, note)
            flash(f"{r['name'].title()}: {STATUS[nxt].lower()}.", "ok")
        get_db().commit()
        return redirect(url_for("loans.approvals"))
    clauses, args = [], []
    if me:
        clauses.append("(l.status = 'PENDING_MANAGER' AND l.approver_no = ?)")
        args.append(me["emp_no"])
    if _admin():
        clauses.append("l.status IN ('PENDING_MANAGER', 'PENDING_HR')")
    rows = all_(f"SELECT l.*, p.name product_name, p.kind, {NAME} name, e.designation FROM loan_requests l "
                f"JOIN loan_products p ON p.code = l.product JOIN employees e ON e.emp_no = l.emp_no "
                f"WHERE {' OR '.join(clauses)} ORDER BY l.id", args)
    return render_template("loans/approvals.html", rows=[{"r": r, "pay": pay_of(r["emp_no"])} for r in rows],
                           admin=_admin(), me=me)


# ------------------------------------------------------------------ HR
@bp.route("/requests", methods=["GET", "POST"])
@requires("loans_admin")
def requests():
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        r = _request(request.form.get("id", type=int)) if request.form.get("id") else None
        if action == "post" and r and r["status"] == "APPROVED" and r["kind"] != "IOU":
            err = post_to_payroll(r)
            flash(err or "Posted to the payroll.", "error" if err else "ok")
        elif action == "settle_iou" and r and r["kind"] == "IOU" and r["status"] in ("APPROVED", "SETTLING"):
            spent = request.form.get("spent", type=float)
            returned = request.form.get("returned", type=float)
            spent = r["spent"] if spent is None else spent
            returned = r["returned"] if returned is None else returned
            if spent is None or returned is None:
                flash("Enter what was spent and returned.", "error")
            else:
                short = round(r["amount"] - spent - returned, 2)
                db.execute("UPDATE loan_requests SET spent = ?, returned = ?, settled_at = ?, recovered = ?, "
                           "hr_note = COALESCE(?, hr_note) WHERE id = ?",
                           (spent, returned, _now(), max(short, 0), (request.form.get("note") or "").strip() or None, r["id"]))
                if short > 0:
                    err = post_to_payroll(_request(r["id"]), amount=short)
                    flash(err or f"{short:,.2f} not accounted for is taken off pay in {current_period()}.",
                          "error" if err else "ok")
                else:
                    db.execute("UPDATE loan_requests SET status = 'CLOSED' WHERE id = ?", (r["id"],))
                    flash("Settled and closed.", "ok")
                audit("Settle IOU (HR)", f"spent {spent:,.2f}, returned {returned:,.2f}", emp_no=r["emp_no"])
        elif action == "cancel" and r and r["status"] in ("PENDING_MANAGER", "PENDING_HR", "APPROVED"):
            db.execute("UPDATE loan_requests SET status = 'CANCELLED', hr_by = ?, hr_at = ? WHERE id = ?",
                       (_who(), _now(), r["id"]))
            audit("Cancel request (HR)", r["product_name"], emp_no=r["emp_no"])
        elif action == "record":
            emp = one("SELECT * FROM employees WHERE emp_no = ?", (request.form.get("emp_no"),))
            p = one("SELECT * FROM loan_products WHERE code = ?", (request.form.get("product"),))
            amount = request.form.get("amount", type=float) or 0
            if not emp or not p:
                flash("Choose the staff member and the type.", "error")
            else:
                inst, months, problems = check(emp, p, amount, request.form.get("months", type=int) or 1,
                                               ignore_limits=bool(request.form.get("override")))
                if problems:
                    for pr in problems:
                        flash(pr, "error")
                else:
                    cur = db.execute("INSERT INTO loan_requests (emp_no, product, amount, months, instalment, purpose, "
                                     "status, hr_by, hr_at, hr_note, created_by) VALUES (?,?,?,?,?,?,'APPROVED',?,?,?,?)",
                                     (emp["emp_no"], p["code"], amount, months, inst,
                                      (request.form.get("purpose") or "").strip() or None, _who(), _now(),
                                      "Recorded by HR", _who()))
                    audit("Record " + p["name"].lower(), f"{amount:,.2f}", emp_no=emp["emp_no"])
                    if p["kind"] != "IOU":
                        err = post_to_payroll(_request(cur.lastrowid))
                        flash(err or "Recorded and posted to the payroll.", "error" if err else "ok")
                    else:
                        flash("Recorded.", "ok")
        db.commit()
        return redirect(url_for("loans.requests", status=request.args.get("status", "")))
    status = request.args.get("status", "")
    sql = (f"SELECT l.*, p.name product_name, p.kind, {NAME} name FROM loan_requests l "
           f"JOIN loan_products p ON p.code = l.product JOIN employees e ON e.emp_no = l.emp_no")
    args: list = []
    if status == "open":
        sql += " WHERE l.status IN ('PENDING_MANAGER','PENDING_HR','APPROVED','SETTLING')"
    elif status:
        sql += " WHERE l.status = ?"
        args.append(status)
    rows = all_(sql + " ORDER BY l.id DESC LIMIT 400", args)
    period = current_period()
    balances = {(t["emp_no"], t["ed_no"]): t["balance"] for t in all_(
        "SELECT emp_no, ed_no, balance FROM transactions WHERE period = ?", (period,))}
    staff = all_(f"SELECT e.emp_no, {NAME} name FROM employees e WHERE e.terminated = 0 ORDER BY e.first_name")
    products = all_("SELECT * FROM loan_products ORDER BY sort, code")
    missing_ed = [p["name"] for p in products if p["active"] and p["kind"] != "IOU" and not p["ed_no"]]
    return render_template("loans/requests.html", rows=rows, status=status, statuses=STATUS, balances=balances,
                           staff=staff, products=products, missing_ed=missing_ed, period=period)
