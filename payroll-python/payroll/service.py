"""Database-backed payroll routines: run payroll and close the month."""
from __future__ import annotations

from dataclasses import asdict

from . import calc
from .db import all_, audit, current_period, get_db, one, settings


def _rows(rows):
    return [dict(r) for r in rows]


def active_employees(emp_from: str | None = None, emp_to: str | None = None):
    # Someone hired to start after this month (from recruitment, say) is left out until their first month.
    sql = ("SELECT * FROM employees WHERE terminated = 0 AND on_payroll = 1 AND (employment_date IS NULL "
           "OR employment_date NOT GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-*' OR employment_date <= ?)")
    args: list = [current_period() + "-31"]
    if emp_from:
        sql += " AND emp_no >= ?"
        args.append(emp_from)
    if emp_to:
        sql += " AND emp_no <= ?"
        args.append(emp_to)
    return _rows(all_(sql + " ORDER BY emp_no", args))


def run_payroll(emp_from: str | None = None, emp_to: str | None = None) -> int:
    """Compute the current period for the chosen employees, replacing any earlier run. Returns the count."""
    return _run(emp_from, emp_to)[0]


def _run(emp_from=None, emp_to=None) -> tuple[int, dict[int, dict]]:
    """Run the payroll; returns (employees processed, {transaction id: {computed, interest}})."""
    db = get_db()
    period = current_period()
    s = dict(settings())
    eds = {r["ed_no"]: dict(r) for r in all_("SELECT * FROM ed_types")}
    paye = _rows(all_("SELECT * FROM paye_rates"))
    nhif = _rows(all_("SELECT * FROM nhif_rates"))
    pensions = {r["code"]: dict(r) for r in all_("SELECT * FROM pension_schemes")}
    count, archive = 0, {}
    for emp in active_employees(emp_from, emp_to):
        txs = _rows(all_("SELECT * FROM transactions WHERE emp_no = ? AND period = ?", (emp["emp_no"], period)))
        bens = _rows(all_(
            "SELECT b.amount, t.description, t.gl_code FROM monthly_benefits b "
            "JOIN benefit_types t ON t.code = b.code WHERE b.emp_no = ? AND b.period = ?",
            (emp["emp_no"], period)))
        grat = one("SELECT COALESCE(SUM(total_tax),0) t FROM gratuity WHERE emp_no = ? AND period = ?",
                   (emp["emp_no"], period))["t"]
        res = calc.compute(emp, txs, eds, bens, s, paye, nhif, pensions.get(emp.get("pension_code") or ""), grat)

        db.execute("DELETE FROM payslip_lines WHERE period = ? AND emp_no = ?", (period, emp["emp_no"]))
        for i, ln in enumerate(res.lines, start=1):
            d = asdict(ln)
            db.execute("INSERT INTO payslip_lines (period, emp_no, line_no, section, ed_no, description, amount, "
                       "balance, gl_code) VALUES (?,?,?,?,?,?,?,?,?)",
                       (period, emp["emp_no"], i, d["section"], d["ed_no"], d["description"], d["amount"],
                        d["balance"], d["gl_code"]))
        cols = list(res.totals.keys())
        db.execute(f"INSERT OR REPLACE INTO payroll_results (period, emp_no, {','.join(cols)}, closed) "
                   f"VALUES (?,?,{','.join('?' * len(cols))},0)",
                   [period, emp["emp_no"], *res.totals.values()])
        count += 1
        archive.update({a["id"]: a for a in res.archive})
    audit("Run payroll", f"{period}: {count} employees ({emp_from or 'first'} to {emp_to or 'last'})")
    db.commit()
    return count, archive


def close_month() -> str:
    """Archive the month, carry constant entries forward, update loan and savings balances, move on a month."""
    db = get_db()
    s = settings()
    period = current_period()
    if not one("SELECT 1 FROM payroll_results WHERE period = ?", (period,)):
        raise ValueError("Run the payroll for this month before closing it.")
    nxt_year, nxt_month = (s["year"] + 1, 1) if s["month"] == 12 else (s["year"], s["month"] + 1)
    nxt = f"{nxt_year}-{nxt_month:02d}"
    eds = {r["ed_no"]: dict(r) for r in all_("SELECT * FROM ed_types")}

    # Computed amounts and interest come from a fresh run so the archive matches the payslips.
    computed = _run()[1]

    for emp in _rows(all_("SELECT * FROM employees")):
        txs = _rows(all_("SELECT * FROM transactions WHERE emp_no = ? AND period = ?", (emp["emp_no"], period)))
        for t in txs:
            c = computed.get(t["id"], {"computed": t["amount"], "interest": 0})
            db.execute("INSERT INTO transactions_archive (emp_no, period, ed_no, amount, units, balance, interest, "
                       "computed, constant) VALUES (?,?,?,?,?,?,?,?,?)",
                       (t["emp_no"], period, t["ed_no"], t["amount"], t["units"], t["balance"],
                        c["interest"], c["computed"], t["constant"]))
            if not t["constant"] or emp["terminated"]:
                continue
            cat = eds[t["ed_no"]]["category"]
            amount, balance = t["amount"], t["balance"]
            if cat == "L":
                paid = min(amount, balance) if balance > 0 else amount
                balance = round(balance - paid, 2)
                if balance <= 0:
                    continue          # loan cleared
                amount = min(amount, balance)
            elif cat == "S":
                balance = round(balance + amount, 2)
            db.execute("INSERT INTO transactions (emp_no, period, ed_no, amount, units, balance, constant) "
                       "VALUES (?,?,?,?,?,?,1)", (t["emp_no"], nxt, t["ed_no"], amount, t["units"], balance))

        pr = one("SELECT overdrawn_cfwd FROM payroll_results WHERE period = ? AND emp_no = ?",
                 (period, emp["emp_no"]))
        db.execute("UPDATE employees SET overdrawn_bfwd = ? WHERE emp_no = ?",
                   (pr["overdrawn_cfwd"] if pr else 0, emp["emp_no"]))

    db.execute("INSERT INTO monthly_benefits (emp_no, period, code, amount) "
               "SELECT b.emp_no, ?, b.code, b.amount FROM monthly_benefits b "
               "JOIN benefit_types t ON t.code = b.code WHERE b.period = ? AND t.carry_forward = 1", (nxt, period))
    db.execute("DELETE FROM transactions WHERE period = ?", (period,))
    db.execute("UPDATE payroll_results SET closed = 1 WHERE period = ?", (period,))
    db.execute("UPDATE settings SET year = ?, month = ? WHERE id = 1", (nxt_year, nxt_month))
    audit("Close month", f"Closed {period}; now {nxt}")
    db.commit()
    return nxt
