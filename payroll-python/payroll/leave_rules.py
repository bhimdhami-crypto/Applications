"""Leave rules: Kenyan public holidays, counting leave days, and balances.

Defaults follow the Employment Act (Kenya): 21 working days' annual leave, 7 days' sick leave on full pay and
7 on half pay, 3 months' maternity, 2 weeks' paternity and 1 month's pre-adoptive leave. HR can change every
figure under Leave types.
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

# code, name, days, half-pay days, count mode, gender, carry-over, max per request, needs HR,
# document after, paid, annual, sort
DEFAULT_KINDS = [
    ("ANNUAL", "Annual leave", 21, 0, "working", None, 5, 0, 0, 0, 1, 1, 1),
    ("SICK", "Sick leave", 7, 7, "working", None, 0, 0, 0, 2, 1, 0, 2),
    ("MATERNITY", "Maternity leave", 90, 0, "calendar", "F", 0, 90, 1, 0, 1, 0, 3),
    ("PATERNITY", "Paternity leave", 14, 0, "calendar", "M", 0, 14, 1, 0, 1, 0, 4),
    ("ADOPTION", "Pre-adoptive leave", 30, 0, "calendar", None, 0, 30, 1, 0, 1, 0, 5),
    ("COMPASSIONATE", "Compassionate leave", 5, 0, "working", None, 0, 5, 0, 0, 1, 0, 6),
    ("STUDY", "Study leave", 10, 0, "working", None, 0, 0, 1, 0, 1, 0, 7),
    ("UNPAID", "Unpaid leave", 65, 0, "working", None, 0, 0, 1, 0, 0, 0, 8),
]
KIND_COLS = ("code, name, days_per_year, half_pay_days, count_mode, gender, carry_over_max, max_per_request, "
             "needs_hr, document_after, paid, annual, sort")

STATUS_LABELS = {"PENDING_MANAGER": "Waiting for manager", "PENDING_HR": "Waiting for HR", "APPROVED": "Approved",
                 "DECLINED": "Declined", "CANCELLED": "Cancelled"}
PENDING = ("PENDING_MANAGER", "PENDING_HR")
LIVE = ("PENDING_MANAGER", "PENDING_HR", "APPROVED")

# Eid al-Fitr moves with the moon: these are estimates, confirm against the Gazette notice each year.
EID_AL_FITR = {2024: date(2024, 4, 10), 2025: date(2025, 3, 31), 2026: date(2026, 3, 20),
               2027: date(2027, 3, 10), 2028: date(2028, 2, 27), 2029: date(2029, 2, 14), 2030: date(2030, 2, 4)}


def easter(year: int) -> date:
    """Easter Sunday (anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    day = (h + l_ - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def kenya_holidays(year: int) -> list[tuple[str, str]]:
    """Kenya's public holidays for a year as (YYYY-MM-DD, name). A holiday on a Sunday moves to the next free day."""
    e = easter(year)
    days = [(date(year, 1, 1), "New Year's Day"), (e - timedelta(days=2), "Good Friday"),
            (e + timedelta(days=1), "Easter Monday"), (date(year, 5, 1), "Labour Day"),
            (date(year, 6, 1), "Madaraka Day"), (date(year, 10, 10), "Mazingira Day"),
            (date(year, 10, 20), "Mashujaa Day"), (date(year, 12, 12), "Jamhuri Day"),
            (date(year, 12, 25), "Christmas Day"), (date(year, 12, 26), "Boxing Day")]
    if year in EID_AL_FITR:
        days.append((EID_AL_FITR[year], "Idd-ul-Fitr (estimated)"))
    taken = {d for d, _ in days}
    out = []
    for d, name in sorted(days):
        out.append((d, name))
        if d.weekday() == 6:
            nxt = d + timedelta(days=1)
            while nxt in taken or nxt.weekday() >= 5:
                nxt += timedelta(days=1)
            taken.add(nxt)
            out.append((nxt, f"{name} (moved from Sunday)"))
    return [(d.isoformat(), n) for d, n in sorted(out)]


def ensure_leave(conn: sqlite3.Connection):
    """Default leave types, the settings row and Kenyan holidays, the first time only."""
    if not conn.execute("SELECT 1 FROM leave_kinds LIMIT 1").fetchone():
        conn.executemany(f"INSERT INTO leave_kinds ({KIND_COLS}) VALUES ({','.join('?' * 13)})", DEFAULT_KINDS)
    conn.execute("INSERT OR IGNORE INTO leave_settings (id, days_divisor) VALUES (1, 22)")
    conn.execute("INSERT OR IGNORE INTO attendance_settings (id) VALUES (1)")
    if not conn.execute("SELECT 1 FROM loan_products LIMIT 1").fetchone():
        conn.executemany("INSERT INTO loan_products (code, name, kind, max_months, max_times_gross, max_share_net, "
                         "every_months, note, sort) VALUES (?,?,?,?,?,?,?,?,?)", [
            ("ADVANCE", "Salary advance", "ADVANCE", 1, 0, 0.5, 3,
             "Up to half of net pay, once in 3 months, taken off the next salary.", 1),
            ("PERSONAL", "Personal loan", "LOAN", 36, 3, 0, 0, "Up to 3 times monthly gross pay over up to 36 months.", 2),
            ("EMERGENCY", "Emergency loan", "LOAN", 12, 1, 0, 0, "Up to one month's gross pay over up to 12 months.", 3),
            ("EDUCATION", "Education loan", "LOAN", 24, 2, 0, 0, "Up to twice monthly gross pay over up to 24 months.", 4),
            ("IOU", "IOU (cash for work expenses)", "IOU", 1, 0, 0, 0,
             "Settle with receipts within 14 days; anything not accounted for comes off pay.", 5)])
    if not conn.execute("SELECT 1 FROM public_holidays LIMIT 1").fetchone():
        this = date.today().year
        for y in range(this - 2, this + 2):
            conn.executemany("INSERT OR IGNORE INTO public_holidays VALUES (?,?)", kenya_holidays(y))


# ------------------------------------------------------------------ counting days
def parse(s) -> date | None:
    try:
        return date.fromisoformat(str(s)[:10])
    except (TypeError, ValueError):
        return None


def counted_days(conn, start: date, end: date, kind, scheme=None) -> list[date]:
    """The dates between start and end that use up leave. Calendar-day leave counts every day; working-day leave
    skips weekends and public holidays, unless the staff member's leave scheme says Saturdays, Sundays or holidays count."""
    if end < start:
        return []
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    if kind["count_mode"] == "calendar":
        return days
    sat = bool(scheme and scheme["saturday"])
    sun = bool(scheme and scheme["sunday"])
    hol = bool(scheme and scheme["holiday"])
    holidays = set() if hol else {r[0] for r in conn.execute(
        "SELECT holiday_date FROM public_holidays WHERE holiday_date BETWEEN ? AND ?",
        (start.isoformat(), end.isoformat()))}
    return [d for d in days if not ((d.weekday() == 5 and not sat) or (d.weekday() == 6 and not sun)
                                    or d.isoformat() in holidays)]


def scheme_for(conn, emp):
    return conn.execute("SELECT * FROM leave_types WHERE code = ?", (emp["leave_code"],)).fetchone() \
        if emp["leave_code"] else None


def kind_applies(kind, emp) -> bool:
    if not kind["gender"]:
        return True
    return (emp["sex"] or "").strip()[:1].upper() == kind["gender"]


# ------------------------------------------------------------------ balances
def entitlement(conn, kind, emp, year: int) -> float:
    if kind["annual"]:
        scheme = scheme_for(conn, emp)
        days = scheme["days"] if scheme and scheme["days"] else kind["days_per_year"]
        joined = parse(emp["employment_date"])
        if joined and joined.year > year:
            return 0.0
        if joined and joined.year == year:     # pro-rated by the months left, counting the join month if before the 16th
            months = 12 - joined.month + (1 if joined.day <= 15 else 0)
            return round(days * months / 12 * 2) / 2
        return float(days)
    return float(kind["days_per_year"] + kind["half_pay_days"])


def _sum(conn, sql, args) -> float:
    return float(conn.execute(sql, args).fetchone()[0] or 0)


def used(conn, emp_no, kind_code, year, statuses) -> float:
    marks = ",".join("?" * len(statuses))
    return _sum(conn, f"SELECT SUM(days) FROM leave_requests WHERE emp_no = ? AND kind = ? AND status IN ({marks}) "
                      f"AND substr(start_date, 1, 4) = ?", (emp_no, kind_code, *statuses, str(year)))


def adjusted(conn, emp_no, kind_code, year) -> float:
    return _sum(conn, "SELECT SUM(days) FROM leave_adjustments WHERE emp_no = ? AND kind = ? AND year = ?",
                (emp_no, kind_code, year))


def carried(conn, kind, emp, year: int) -> float:
    """Unused days brought forward, up to the carry-over limit, counted from the first year with any leave record."""
    cap = kind["carry_over_max"] or 0
    if cap <= 0:
        return 0.0
    first = conn.execute(
        "SELECT MIN(y) FROM (SELECT CAST(substr(start_date, 1, 4) AS INTEGER) y FROM leave_requests "
        "WHERE emp_no = ? AND kind = ? UNION ALL SELECT year FROM leave_adjustments WHERE emp_no = ? AND kind = ?)",
        (emp["emp_no"], kind["code"], emp["emp_no"], kind["code"])).fetchone()[0]
    if not first or first >= year:
        return 0.0
    c = 0.0
    for y in range(first, year):
        bal = (entitlement(conn, kind, emp, y) + c + adjusted(conn, emp["emp_no"], kind["code"], y)
               - used(conn, emp["emp_no"], kind["code"], y, ("APPROVED",)))
        c = min(cap, max(0.0, bal))
    return c


def balance(conn, kind, emp, year: int) -> dict:
    ent = entitlement(conn, kind, emp, year)
    cf = carried(conn, kind, emp, year)
    adj = adjusted(conn, emp["emp_no"], kind["code"], year)
    taken = used(conn, emp["emp_no"], kind["code"], year, ("APPROVED",))
    pending = used(conn, emp["emp_no"], kind["code"], year, PENDING)
    return {"kind": kind, "entitled": ent, "carried": cf, "adjusted": adj, "taken": taken, "pending": pending,
            "available": round(ent + cf + adj - taken - pending, 2)}


def balances(conn, emp, year: int) -> list[dict]:
    kinds = conn.execute("SELECT * FROM leave_kinds WHERE active = 1 ORDER BY sort, code").fetchall()
    return [balance(conn, k, emp, year) for k in kinds if kind_applies(k, emp)]


# ------------------------------------------------------------------ payroll
def pay_cuts(conn, emp, period: str) -> list[dict]:
    """Days in a payroll month that are not on full pay: unpaid leave (cut 1) and sick leave past its full-pay days (cut 0.5)."""
    y, m = int(period[:4]), int(period[5:7])
    first = date(y, m, 1)
    last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))
    scheme = scheme_for(conn, emp)
    out = []
    reqs = conn.execute(
        "SELECT r.*, k.name kind_name, k.paid, k.days_per_year, k.half_pay_days, k.count_mode, k.code kcode FROM leave_requests r "
        "JOIN leave_kinds k ON k.code = r.kind WHERE r.emp_no = ? AND r.status = 'APPROVED' "
        "AND (k.paid = 0 OR k.half_pay_days > 0) AND r.start_date <= ? AND substr(r.start_date, 1, 4) >= ? "
        "ORDER BY r.start_date", (emp["emp_no"], last.isoformat(), str(y - 1))).fetchall()
    used_full: dict[tuple, float] = {}
    for r in reqs:
        days = counted_days(conn, parse(r["start_date"]), parse(r["end_date"]), r, scheme)
        if r["days"] == 0.5:
            days = days[:1]
        weight = 0.5 if r["days"] == 0.5 else 1.0
        key = (r["kcode"], r["start_date"][:4])
        cut_days = 0.0
        for d in days:
            if r["paid"] == 0:
                cut = 1.0
            else:                          # sick leave: full pay first, then half pay
                done = used_full.get(key, 0.0)
                cut = 0.0 if done + weight <= r["days_per_year"] else 0.5
                used_full[key] = done + weight
            if first <= d <= last:
                cut_days += cut * weight
        if cut_days:
            out.append({"request": r, "cut_days": cut_days})
    return out
