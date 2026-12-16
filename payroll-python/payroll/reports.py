"""Reports: payslips, statutory lists, payment lists, summaries, annual returns and exports."""
from __future__ import annotations

import csv
import io
from collections import OrderedDict

from flask import Blueprint, Response, abort, render_template, request

from . import calc
from .auth import requires
from .db import all_, current_period, one

bp = Blueprint("reports", __name__, url_prefix="/reports")

NAME = "TRIM(e.first_name || ' ' || COALESCE(e.middle_name || ' ', '') || e.surname)"

# key -> (category, title, needs)   needs: period | year | none
CATALOGUE = OrderedDict([
    ("payslips", ("Payslips", "Payslips", "period")),
    ("net_pay", ("Payments", "Net pay list", "period")),
    ("bank_payments", ("Payments", "Bank payment list", "period")),
    ("paymaster", ("Payments", "Paymaster (payroll register)", "period")),
    ("labels", ("Payments", "Net pay labels", "period")),
    ("paye", ("Deductions", "P.A.Y.E. report", "period")),
    ("nssf", ("Deductions", "N.S.S.F. report", "period")),
    ("nssf_standard", ("Deductions", "N.S.S.F. employer's standard contribution", "period")),
    ("nhif", ("Deductions", "S.H.I.F. (N.H.I.F.) report", "period")),
    ("housing_levy", ("Deductions", "Affordable Housing Levy report", "period")),
    ("ed_report", ("Deductions", "ED report (one earning or deduction)", "period")),
    ("coinage", ("Summaries", "Coinage analysis", "period")),
    ("department_totals", ("Summaries", "Departmental payroll totals", "period")),
    ("company_totals", ("Summaries", "Company payroll totals", "period")),
    ("gl_journal", ("Summaries", "General ledger journal (accounting export)", "period")),
    ("overdrawn", ("Report lists", "Overpaid (overdrawn) employees", "period")),
    ("audit", ("Report lists", "Payroll audit trail", "none")),
    ("p9a", ("Annual", "P9A tax deduction card", "year")),
    ("p10", ("Annual", "P10 employer's certificate", "year")),
    ("p10a", ("Annual", "P10A supporting list", "year")),
    ("nhif_summary", ("Annual", "S.H.I.F. (N.H.I.F.) summary", "year")),
    ("levy_summary", ("Annual", "Housing levy summary", "year")),
    ("nssf_summary", ("Annual", "N.S.S.F. summary", "year")),
    ("bank_codes", ("Misc reports", "Bank codes", "none")),
])


def periods():
    rows = [r["period"] for r in all_("SELECT DISTINCT period FROM payroll_results ORDER BY period DESC")]
    cur = current_period()
    return rows if cur in rows else [cur] + rows


def years():
    ys = sorted({p[:4] for p in periods()}, reverse=True)
    return ys


@bp.route("/")
@requires("reports")
def index():
    cats: dict[str, list] = OrderedDict()
    for key, (cat, title, _n) in CATALOGUE.items():
        cats.setdefault(cat, []).append((key, title))
    return render_template("reports/index.html", cats=cats)


def _table(title, columns, rows, totals=(), subtitle=""):
    """columns: [(key, label, kind)] kind: text | money | int"""
    tot = {c: sum((r.get(c) or 0) for r in rows) for c in totals}
    return dict(title=title, subtitle=subtitle, columns=columns, rows=rows, totals=tot)


def _period_rows(period, extra_where="", args=()):
    rows = [dict(r) for r in all_(
        f"SELECT r.*, {NAME} name, e.pin_no, e.nssf_no, e.nhif_no, e.id_no, e.department, e.bank_ref, "
        f"e.bank_account, e.payment_type, d.description dept, b.name bank, b.branch "
        f"FROM payroll_results r JOIN employees e ON e.emp_no = r.emp_no "
        f"LEFT JOIN departments d ON d.code = e.department LEFT JOIN bank_codes b ON b.bank_ref = e.bank_ref "
        f"WHERE r.period = ? {extra_where} ORDER BY r.emp_no", (period, *args))]
    for r in rows:
        r["currency"] = r.get("currency") or "KES"
        if r.get("net_pay_fx") is None:
            r["net_pay_fx"] = r["net_pay"]
    return rows


def build(key: str, period: str, year: str, ed_no: int | None):
    M, T, I = "money", "text", "int"  # noqa: N806
    if key == "net_pay":
        rows = _period_rows(period)
        return _table("Net pay list", [("emp_no", "Staff no", T), ("name", "Name", T), ("dept", "Department", T),
                                       ("payment_type", "Mode", T), ("net_pay", "Net pay (KES)", M),
                                       ("currency", "Paid in", T), ("net_pay_fx", "Amount paid", M)],
                      rows, ["net_pay"])
    if key == "bank_payments":
        rows = _period_rows(period, "AND e.payment_type = 'Bank'")
        return _table("Bank payment list", [("emp_no", "Staff no", T), ("name", "Name", T), ("bank_ref", "Bank code", T),
                                            ("bank", "Bank", T), ("branch", "Branch", T),
                                            ("bank_account", "Account", T), ("currency", "Currency", T),
                                            ("net_pay_fx", "Amount", M)],
                      rows, [], subtitle="Each amount is in the employee's pay currency.")
    if key == "paymaster":
        rows = _period_rows(period)
        return _table("Paymaster", [("emp_no", "Staff no", T), ("name", "Name", T), ("basic", "Basic", M),
                                    ("gross", "Gross", M), ("benefits", "Benefits", M), ("taxable", "Taxable", M),
                                    ("paye", "PAYE", M), ("nssf", "NSSF", M), ("nhif", "SHIF", M),
                                    ("housing_levy", "Housing levy", M), ("pension", "Pension", M), ("other_deductions", "Other ded.", M),
                                    ("total_deductions", "Total ded.", M), ("net_pay", "Net pay", M)],
                      rows, ["basic", "gross", "benefits", "taxable", "paye", "nssf", "nhif", "housing_levy", "pension",
                             "other_deductions", "total_deductions", "net_pay"])
    if key == "labels":
        return dict(title="Net pay labels", labels=_period_rows(period))
    if key == "paye":
        rows = [r for r in _period_rows(period) if r["paye"]]
        return _table("P.A.Y.E. report", [("emp_no", "Staff no", T), ("name", "Name", T), ("pin_no", "PIN", T),
                                          ("taxable", "Taxable pay", M), ("tax_charged", "Tax charged", M),
                                          ("mpr", "Relief", M), ("paye", "P.A.Y.E.", M)],
                      rows, ["taxable", "tax_charged", "mpr", "paye"])
    if key in ("nssf", "nssf_standard"):
        rows = [r for r in _period_rows(period) if r["nssf"]]
        for r in rows:
            r["employer"] = r["nssf"]
            r["total"] = r["nssf"] * 2
        cols = [("emp_no", "Staff no", T), ("name", "Name", T), ("nssf_no", "NSSF no", T), ("id_no", "ID no", T),
                ("gross", "Gross pay", M), ("nssf_tier1", "Tier I", M), ("nssf_tier2", "Tier II", M),
                ("nssf", "Employee", M), ("employer", "Employer", M), ("total", "Total", M)]
        return _table("N.S.S.F. employer's standard contribution" if key == "nssf_standard" else "N.S.S.F. report",
                      cols, rows, ["gross", "nssf_tier1", "nssf_tier2", "nssf", "employer", "total"])
    if key == "housing_levy":
        rows = [r for r in _period_rows(period) if r.get("housing_levy")]
        for r in rows:
            r["employer"] = r["housing_levy"]
            r["total"] = r["housing_levy"] * 2
        return _table("Affordable Housing Levy report",
                      [("emp_no", "Staff no", T), ("name", "Name", T), ("id_no", "ID no", T), ("pin_no", "PIN", T),
                       ("gross", "Gross pay", M), ("housing_levy", "Employee", M), ("employer", "Employer", M),
                       ("total", "Total", M)], rows, ["gross", "housing_levy", "employer", "total"])
    if key == "nhif":
        rows = [r for r in _period_rows(period) if r["nhif"]]
        return _table("S.H.I.F. (N.H.I.F.) report", [("emp_no", "Staff no", T), ("name", "Name", T),
                                                     ("nhif_no", "SHA / NHIF no", T), ("id_no", "ID no", T),
                                                     ("gross", "Gross pay", M), ("nhif", "Contribution", M)],
                      rows, ["gross", "nhif"])
    if key == "ed_report":
        if not ed_no:
            return dict(title="ED report", needs_ed=True)
        ed = one("SELECT * FROM ed_types WHERE ed_no = ?", (ed_no,))
        rows = [dict(r) for r in all_(
            f"SELECT p.emp_no, {NAME} name, p.description, p.amount, p.balance FROM payslip_lines p "
            f"JOIN employees e ON e.emp_no = p.emp_no WHERE p.period = ? AND p.ed_no = ? ORDER BY p.emp_no, p.line_no",
            (period, ed_no))]
        return _table(f"ED report: {ed['description'] if ed else ed_no}",
                      [("emp_no", "Staff no", T), ("name", "Name", T), ("description", "Line", T),
                       ("amount", "Amount", M), ("balance", "Balance", M)], rows, ["amount"])
    if key == "coinage":
        rows = [r for r in _period_rows(period, "AND e.payment_type = 'Cash'")]
        for r in rows:
            for d, n in calc.coinage(r["net_pay"]).items():
                r[f"d{d}"] = n
        cols = [("emp_no", "Staff no", T), ("name", "Name", T), ("net_pay", "Net pay", M)] + \
               [(f"d{d}", str(d), I) for d in calc.DENOMINATIONS]
        return _table("Coinage analysis (cash-paid staff)", cols, rows,
                      ["net_pay"] + [f"d{d}" for d in calc.DENOMINATIONS])
    if key == "department_totals":
        rows = [dict(r) for r in all_(
            "SELECT COALESCE(d.description, e.department, '(none)') dept, COUNT(*) staff, SUM(r.gross) gross, "
            "SUM(r.paye) paye, SUM(r.nssf) nssf, SUM(r.nhif) nhif, SUM(r.housing_levy) levy, SUM(r.pension) pension, "
            "SUM(r.other_deductions) other, SUM(r.total_deductions) ded, SUM(r.net_pay) net "
            "FROM payroll_results r JOIN employees e ON e.emp_no = r.emp_no "
            "LEFT JOIN departments d ON d.code = e.department WHERE r.period = ? GROUP BY dept ORDER BY dept",
            (period,))]
        return _table("Departmental payroll totals",
                      [("dept", "Department", T), ("staff", "Staff", I), ("gross", "Gross", M), ("paye", "PAYE", M),
                       ("nssf", "NSSF", M), ("nhif", "SHIF", M), ("levy", "Housing levy", M), ("pension", "Pension", M),
                       ("other", "Other ded.", M), ("ded", "Total ded.", M), ("net", "Net pay", M)],
                      rows, ["staff", "gross", "paye", "nssf", "nhif", "levy", "pension", "other", "ded", "net"])
    if key == "company_totals":
        rows = [dict(r) for r in all_(
            "SELECT p.section, p.description, COUNT(*) staff, SUM(p.amount) amount FROM payslip_lines p "
            "WHERE p.period = ? AND p.section IN ('Earnings','Benefits','Deductions','Summary') "
            "AND p.description NOT IN ('Total deductions') "
            "GROUP BY p.section, p.description ORDER BY CASE p.section WHEN 'Earnings' THEN 1 WHEN 'Benefits' THEN 2 "
            "WHEN 'Deductions' THEN 3 ELSE 4 END, MIN(p.line_no)", (period,))]
        return _table("Company payroll totals", [("section", "Group", T), ("description", "Item", T),
                                                 ("staff", "Staff", I), ("amount", "Amount", M)], rows)
    if key == "gl_journal":
        rows = [dict(r) for r in all_(
            "SELECT COALESCE(NULLIF(p.gl_code,''), 'N/A') gl_code, p.section, p.description, SUM(p.amount) amount "
            "FROM payslip_lines p WHERE p.period = ? "
            "AND (p.section IN ('Earnings','Deductions') OR p.description = 'Net pay') AND p.amount <> 0 "
            "GROUP BY gl_code, p.section, p.description ORDER BY p.section DESC, gl_code", (period,))]
        for r in rows:
            r["debit"], r["credit"] = (r["amount"], 0.0) if r["section"] == "Earnings" else (0.0, r["amount"])
        return _table("General ledger journal", [("gl_code", "GL code", T), ("description", "Item", T),
                                                 ("debit", "Debit", M), ("credit", "Credit", M)],
                      rows, ["debit", "credit"],
                      subtitle="Earnings are debits; deductions and net pay are credits, so the two columns balance. "
                               "Lines without a GL code show as N/A.")
    if key == "overdrawn":
        rows = _period_rows(period, "AND r.overdrawn_cfwd > 0")
        return _table("Overpaid employees", [("emp_no", "Staff no", T), ("name", "Name", T), ("gross", "Gross", M),
                                             ("total_deductions", "Deductions", M),
                                             ("overdrawn_cfwd", "Overdrawn c/f", M)], rows, ["overdrawn_cfwd"])
    if key == "audit":
        rows = [dict(r) for r in all_("SELECT * FROM audit_log ORDER BY id DESC LIMIT 1000")]
        return _table("Payroll audit trail", [("at", "When", T), ("user", "User", T), ("action", "Action", T),
                                              ("emp_no", "Staff no", T), ("detail", "Detail", T)], rows)
    if key == "bank_codes":
        rows = [dict(r) for r in all_("SELECT * FROM bank_codes ORDER BY bank_ref")]
        return _table("Bank codes", [("bank_ref", "Code", T), ("name", "Bank", T), ("branch", "Branch", T),
                                     ("sfi_code", "SFI", T)], rows)
    if key in ("p10", "nhif_summary", "nssf_summary", "levy_summary"):
        rows = [dict(r) for r in all_(
            "SELECT period, COUNT(*) staff, SUM(gross) gross, SUM(paye) paye, SUM(nssf) nssf, SUM(nhif) nhif, "
            "SUM(housing_levy) levy "
            "FROM payroll_results WHERE period LIKE ? GROUP BY period ORDER BY period", (f"{year}-%",))]
        for r in rows:
            r["nssf_total"] = (r["nssf"] or 0) * 2
            tp = one("SELECT paid_on, cheque_no FROM tax_payments WHERE period = ? LIMIT 1", (r["period"],))
            r["paid_on"], r["cheque_no"] = (tp["paid_on"], tp["cheque_no"]) if tp else ("", "")
        if key == "p10":
            return _table(f"P10 employer's certificate {year}",
                          [("period", "Month", T), ("staff", "Staff", I), ("paye", "P.A.Y.E.", M),
                           ("paid_on", "Date paid", T), ("cheque_no", "Cheque no", T)], rows, ["paye"])
        if key == "nhif_summary":
            return _table(f"S.H.I.F. (N.H.I.F.) summary {year}", [("period", "Month", T), ("staff", "Staff", I),
                                                                   ("nhif", "Contribution", M)], rows, ["nhif"])
        if key == "levy_summary":
            for r in rows:
                r["levy_total"] = (r["levy"] or 0) * 2
            return _table(f"Housing levy summary {year}", [("period", "Month", T), ("staff", "Staff", I),
                                                           ("levy", "Employee", M), ("levy_total", "With employer", M)],
                          rows, ["levy", "levy_total"])
        return _table(f"N.S.S.F. summary {year}", [("period", "Month", T), ("staff", "Staff", I),
                                                    ("nssf", "Employee", M), ("nssf_total", "With employer", M)],
                      rows, ["nssf", "nssf_total"])
    if key == "p10a":
        rows = [dict(r) for r in all_(
            f"SELECT r.emp_no, {NAME} name, e.pin_no, SUM(r.gross) gross, SUM(r.taxable) taxable, SUM(r.paye) paye "
            f"FROM payroll_results r JOIN employees e ON e.emp_no = r.emp_no WHERE r.period LIKE ? "
            f"GROUP BY r.emp_no ORDER BY r.emp_no", (f"{year}-%",))]
        return _table(f"P10A supporting list {year}", [("emp_no", "Staff no", T), ("name", "Name", T),
                                                        ("pin_no", "PIN", T), ("gross", "Gross pay", M),
                                                        ("taxable", "Taxable pay", M), ("paye", "P.A.Y.E.", M)],
                      rows, ["gross", "taxable", "paye"])
    abort(404)


P9A_KEYS = ["a", "b", "c", "d", "e1", "e2", "e3", "e", "f", "g", "h", "i", "j", "k", "l", "m", "n", "o"]


def p9a_row(r: dict) -> dict:
    """One month of the KRA P9A tax deduction card (2025 layout), rebuilt from a payroll_results row."""
    v = lambda k: r.get(k) or 0.0
    b = v("benefits") + v("loan_benefit")                  # B benefits, non-cash (incl. low-interest loans)
    c = v("housing")                                       # C value of quarters
    d = v("taxable_earnings") + b + c                      # D total gross pay
    a = d - b - c                                          # A basic salary: all taxable cash pay
    e = v("pension_relief")                                # E allowed: lowest of E1, E2, E3
    f = v("housing_levy")                                  # F Affordable Housing Levy
    i = v("housing_relief")                                # I owner-occupied interest
    k = v("taxable")                                       # K chargeable pay
    # G SHIF: deductible from December 2024. Older months (NHIF) gave a relief instead, so count it only
    # when the gap between gross and chargeable pay shows it was deducted.
    g = v("nhif") if v("nhif") and d - k - e - f - i >= v("nhif") - 1 else 0.0
    h = 0.0                                                # H Post Retirement Medical Fund: not used here
    # Months imported from Payroll Plus carry no levy figure, although the old program deducted 1.5% before
    # tax. Show it when the card's gap between gross and chargeable pay is exactly that levy.
    if not f and d > 0 and abs((d - k - e - g - i) - 0.015 * d) <= 1:
        f = round(0.015 * d, 2)
    return dict(period=r["period"], a=a, b=b, c=c, d=d, e1=round(a * 0.3, 2), e2=v("nssf") + v("pension"),
                e3=30_000.0 if r["period"] >= "2024-12" else 20_000.0, e=e, f=f, g=g, h=h, i=i,
                j=e + f + g + h + i, k=k, l=v("tax_charged"), m=v("mpr"), n=v("insurance_relief"), o=v("paye"))


def p9a(year: str, emp_no: str | None):
    emps = all_(f"SELECT e.*, {NAME} name FROM employees e "
                f"WHERE emp_no IN (SELECT emp_no FROM payroll_results WHERE period LIKE ?) "
                + ("AND emp_no = ? " if emp_no else "") + "ORDER BY emp_no",
                (f"{year}-%", emp_no) if emp_no else (f"{year}-%",))
    cards = []
    for e in emps:
        months = [p9a_row(dict(r)) for r in all_("SELECT * FROM payroll_results WHERE emp_no = ? AND period LIKE ? "
                                                  "ORDER BY period", (e["emp_no"], f"{year}-%"))]
        tot = {k: round(sum(m[k] for m in months), 2) for k in P9A_KEYS if k != "e3"}
        tot["e3"] = sum(m["e3"] for m in months)
        cards.append(dict(emp=e, months=months, totals=tot))
    return cards


def _p9a_csv(year: str, cards: list) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf)
    head = ["Employee PIN", "Staff no", "Name", "Month", "A Basic salary", "B Benefits non-cash", "C Value of quarters",
            "D Total gross pay", "E1 30% of A", "E2 Actual", "E3 Fixed", "E Allowed retirement contribution",
            "F Affordable Housing Levy", "G SHIF", "H Post Retirement Medical Fund", "I Owner-occupied interest",
            "J Total deductions", "K Chargeable pay", "L Tax charged", "M Personal relief", "N Insurance relief",
            "O PAYE"]
    w.writerow(head)
    for c in cards:
        for m in [*c["months"], dict(c["totals"], period="Total")]:
            w.writerow([c["emp"]["pin_no"] or "", c["emp"]["emp_no"], c["emp"]["name"], m["period"],
                        *[f"{m[k]:.2f}" for k in P9A_KEYS]])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=P9A_{year}.csv"})


def _payslips(period, emp_from, emp_to, dept):
    sql = (f"SELECT r.*, {NAME} name, e.pin_no, e.nssf_no, e.nhif_no, e.payment_type, e.bank_account, "
           f"d.description dept, p.description pos, b.name bank, b.branch FROM payroll_results r "
           f"JOIN employees e ON e.emp_no = r.emp_no LEFT JOIN departments d ON d.code = e.department "
           f"LEFT JOIN positions p ON p.code = e.position LEFT JOIN bank_codes b ON b.bank_ref = e.bank_ref "
           f"WHERE r.period = ?")
    args: list = [period]
    if emp_from:
        sql += " AND r.emp_no >= ?"
        args.append(emp_from)
    if emp_to:
        sql += " AND r.emp_no <= ?"
        args.append(emp_to)
    if dept:
        sql += " AND e.department = ?"
        args.append(dept)
    slips = []
    for r in all_(sql + " ORDER BY r.emp_no", args):
        lines = all_("SELECT * FROM payslip_lines WHERE period = ? AND emp_no = ? ORDER BY line_no",
                     (period, r["emp_no"]))
        grouped: dict[str, list] = OrderedDict((k, []) for k in ("Earnings", "Benefits", "Taxation", "Deductions",
                                                                 "Summary"))
        for ln in lines:
            if ln["section"] == "Deductions" and not ln["amount"] and not ln["balance"]:
                continue
            grouped[ln["section"]].append(ln)
        slips.append(dict(r=r, lines=grouped))
    return slips


@bp.route("/<key>")
@requires("reports")
def show(key):
    if key not in CATALOGUE:
        abort(404)
    _cat, title, needs = CATALOGUE[key]
    period = request.args.get("period") or current_period()
    year = request.args.get("year") or current_period()[:4]
    ctx = dict(key=key, title=title, needs=needs, period=period, year=year, periods=periods(), years=years())
    if key == "payslips":
        per_page = int(request.args.get("per_page", 1))
        slips = _payslips(period, request.args.get("emp_from"), request.args.get("emp_to"),
                          request.args.get("dept"))
        return render_template("reports/payslips.html", slips=slips, per_page=per_page,
                               employees=all_("SELECT emp_no, first_name, surname FROM employees ORDER BY emp_no"),
                               departments=all_("SELECT * FROM departments ORDER BY code"), **ctx)
    if key == "p9a":
        cards = p9a(year, request.args.get("emp_no") or None)
        if request.args.get("format") == "csv":
            return _p9a_csv(year, cards)
        return render_template("reports/p9a.html", cards=cards, p9_keys=P9A_KEYS,
                               employees=all_("SELECT emp_no, first_name, surname FROM employees ORDER BY emp_no"),
                               **ctx)
    ed_no = request.args.get("ed_no", type=int)
    report = build(key, period, year, ed_no)
    if request.args.get("format") == "csv" and "columns" in report:
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow([c[1] for c in report["columns"]])
        for r in report["rows"]:
            w.writerow([r.get(c[0], "") for c in report["columns"]])
        if report["totals"]:
            w.writerow(["Total" if i == 0 else report["totals"].get(c[0], "") for i, c in enumerate(report["columns"])])
        fname = f"{key}_{period if needs == 'period' else year}.csv"
        return Response(buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename={fname}"})
    return render_template("reports/table.html", report=report, ed_no=ed_no,
                           eds=all_("SELECT ed_no, description FROM ed_types ORDER BY ed_no"), **ctx)
