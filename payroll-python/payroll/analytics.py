"""HR analytics for the company: headcount, its make-up, joiners and leavers, turnover, leave taken and pay cost."""
from __future__ import annotations

from datetime import date

from flask import Blueprint, g, render_template

from .auth import requires
from .db import all_

bp = Blueprint("analytics", __name__, url_prefix="/analytics")

ISO = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]*"


def _iso(v) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _years(a: date, b: date) -> float:
    return (b - a).days / 365.25


def _band(value, bands):
    if value is None:
        return "Not recorded"
    for label, hi in bands:
        if value < hi:
            return label
    return bands[-1][0]


def _months_back(today: date, n: int) -> list[str]:
    out, y, m = [], today.year, today.month
    for _ in range(n):
        out.append(f"{y}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out[::-1]


def _bars(pairs, total=None) -> list[dict]:
    """[(label, value)] -> rows with the share of the largest value, for drawing bars."""
    top = max((v for _, v in pairs), default=0) or 1
    total = total if total is not None else sum(v for _, v in pairs)
    return [{"label": k, "value": v, "pct": 100 * v / top, "share": (100 * v / total) if total else 0} for k, v in pairs]


@bp.route("/")
@requires("analytics")
def index():
    today = date.today()
    staff = [dict(r) for r in all_(
        "SELECT e.emp_no, e.sex, e.date_of_birth, e.employment_date, e.termination_date, e.terminated, e.category, "
        "COALESCE(d.description, e.department, 'Not set') dept FROM employees e "
        "LEFT JOIN departments d ON d.code = e.department")]
    active = [s for s in staff if not s["terminated"]]
    n = len(active)

    dept: dict[str, int] = {}
    for s in active:
        dept[s["dept"]] = dept.get(s["dept"], 0) + 1
    dept_rows = sorted(dept.items(), key=lambda x: (-x[1], x[0]))
    if len(dept_rows) > 12:   # the long tail folds into Other
        dept_rows = dept_rows[:11] + [("Other departments", sum(v for _, v in dept_rows[11:]))]

    def sex(v):
        v = (v or "").strip().upper()[:1]
        return {"M": "Men", "F": "Women"}.get(v, "Not recorded")
    gender = {"Women": 0, "Men": 0, "Not recorded": 0}
    for s in active:
        gender[sex(s["sex"])] += 1

    age_bands = [("Under 25", 25), ("25 to 34", 35), ("35 to 44", 45), ("45 to 54", 55), ("55 and over", 999)]
    ages: dict[str, int] = {b: 0 for b, _ in age_bands} | {"Not recorded": 0}
    ten_bands = [("Under 1 year", 1), ("1 to 2 years", 3), ("3 to 5 years", 6), ("6 to 10 years", 11), ("Over 10 years", 999)]
    tenure: dict[str, int] = {b: 0 for b, _ in ten_bands} | {"Not recorded": 0}
    age_sum = age_n = ten_sum = ten_n = 0.0
    for s in active:
        dob, start = _iso(s["date_of_birth"]), _iso(s["employment_date"])
        a = _years(dob, today) if dob else None
        t = _years(start, today) if start and start <= today else None
        ages[_band(a, age_bands)] += 1
        tenure[_band(t, ten_bands)] += 1
        if a is not None:
            age_sum, age_n = age_sum + a, age_n + 1
        if t is not None:
            ten_sum, ten_n = ten_sum + t, ten_n + 1

    months = _months_back(today, 12)
    joiners = {m: 0 for m in months}
    leavers = {m: 0 for m in months}
    for s in staff:
        j, l = _iso(s["employment_date"]), _iso(s["termination_date"])
        if j and j.strftime("%Y-%m") in joiners:
            joiners[j.strftime("%Y-%m")] += 1
        if s["terminated"] and l and l.strftime("%Y-%m") in leavers:
            leavers[l.strftime("%Y-%m")] += 1
    year_ago = date(today.year - 1, today.month, min(today.day, 28))
    then = sum(1 for s in staff if (_iso(s["employment_date"]) or date.min) <= year_ago
               and not (s["terminated"] and (_iso(s["termination_date"]) or date.min) <= year_ago))
    left_12 = sum(leavers.values())
    avg_head = (n + then) / 2
    turnover = 100 * left_12 / avg_head if avg_head else None

    leave = all_("SELECT k.name, SUM(r.days) days FROM leave_requests r JOIN leave_kinds k ON k.code = r.kind "
                 "WHERE r.status = 'APPROVED' AND substr(r.start_date, 1, 4) = ? GROUP BY k.name ORDER BY days DESC",
                 (str(today.year),))
    pay = []
    if "reports" in g.perms:
        pay = all_("SELECT period, COUNT(*) n, SUM(gross) gross, SUM(net_pay) net FROM payroll_results "
                   "GROUP BY period ORDER BY period DESC LIMIT 12")[::-1]
    stats = {"headcount": n, "joiners": sum(joiners.values()), "leavers": left_12, "turnover": turnover,
             "age": age_sum / age_n if age_n else None, "tenure": ten_sum / ten_n if ten_n else None,
             "women": 100 * gender["Women"] / (gender["Women"] + gender["Men"]) if gender["Women"] + gender["Men"] else None,
             "recorded_gender": gender["Women"] + gender["Men"]}
    return render_template(
        "analytics/index.html", stats=stats, dept=_bars(dept_rows), gender=gender,
        ages=_bars([(k, v) for k, v in ages.items() if k != "Not recorded" or v]),
        tenure=_bars([(k, v) for k, v in tenure.items() if k != "Not recorded" or v]),
        joiners=_bars([(m, joiners[m]) for m in months]), leavers=_bars([(m, leavers[m]) for m in months]),
        leave=_bars([(r["name"], r["days"]) for r in leave]),
        pay=_bars([(r["period"], round(r["gross"] or 0)) for r in pay]), pay_rows=pay, today=today)
