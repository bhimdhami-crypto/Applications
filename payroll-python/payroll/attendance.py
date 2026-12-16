"""Attendance: staff clock in and out from My space, managers see who is in today, and HR keeps the register:
corrections, working hours and a monthly summary of days present, late, absent and on leave."""
from __future__ import annotations

import calendar
import csv
import io
from datetime import date, datetime, timedelta

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, session, url_for

from .auth import login_required, requires
from .db import all_, audit, get_db, one

bp = Blueprint("attendance", __name__, url_prefix="/attendance")

NAME = "TRIM(e.first_name || ' ' || COALESCE(e.middle_name || ' ', '') || e.surname)"
STATUS_CLASS = {"Present": "ok", "Late": "warn", "Absent": "error", "Leave": "info", "Holiday": "", "Weekend": "",
                "Not in yet": "warn", "Clocked in": "ok"}


def _admin() -> bool:
    return "attendance_admin" in g.perms


def _who() -> str:
    me = g.get("me")
    return f"{me['first_name']} {me['surname']}".title() if me else (session.get("user_name") or "")


def settings() -> dict:
    s = one("SELECT * FROM attendance_settings WHERE id = 1")
    return dict(s) if s else {"start_time": "08:00", "end_time": "17:00", "grace_minutes": 15, "saturday": 0}


def _late_after(s) -> str:
    h, m = map(int, s["start_time"].split(":"))
    t = datetime(2000, 1, 1, h, m) + timedelta(minutes=s["grace_minutes"] or 0)
    return t.strftime("%H:%M")


def _month(arg: str | None) -> tuple[date, date]:
    try:
        y, m = map(int, (arg or "").split("-"))
        first = date(y, m, 1)
    except ValueError:
        first = date.today().replace(day=1)
    return first, first.replace(day=calendar.monthrange(first.year, first.month)[1])


def _hhmm(v: str | None) -> str | None:
    v = (v or "").strip()
    if not v:
        return None
    try:
        return datetime.strptime(v, "%H:%M").strftime("%H:%M")
    except ValueError:
        raise ValueError(f"'{v}' is not a time such as 08:30.")


class Calendar:
    """Holidays, approved leave and attendance records for a set of staff over a date range, and the status of each day."""

    def __init__(self, emp_nos: list[str], first: date, last: date):
        self.s = settings()
        self.late_after = _late_after(self.s)
        self.today = date.today()
        self.holidays = {r["holiday_date"]: r["name"] for r in all_(
            "SELECT holiday_date, name FROM public_holidays WHERE holiday_date BETWEEN ? AND ?", (first.isoformat(), last.isoformat()))}
        marks = ",".join("?" * len(emp_nos)) or "''"
        self.leave: dict[tuple[str, str], str] = {}
        for r in all_(f"SELECT r.emp_no, r.start_date, r.end_date, k.name FROM leave_requests r "
                      f"JOIN leave_kinds k ON k.code = r.kind WHERE r.status = 'APPROVED' AND r.emp_no IN ({marks}) "
                      f"AND r.end_date >= ? AND r.start_date <= ?", [*emp_nos, first.isoformat(), last.isoformat()]):
            d, end = date.fromisoformat(r["start_date"][:10]), date.fromisoformat(r["end_date"][:10])
            while d <= end:
                self.leave[(r["emp_no"], d.isoformat())] = r["name"]
                d += timedelta(days=1)
        self.records = {(r["emp_no"], r["day"]): r for r in all_(
            f"SELECT * FROM attendance WHERE emp_no IN ({marks}) AND day BETWEEN ? AND ?",
            [*emp_nos, first.isoformat(), last.isoformat()])}

    def working(self, d: date) -> bool:
        return d.weekday() < 5 or (d.weekday() == 5 and self.s["saturday"])

    def status(self, emp, d: date) -> str:
        key = d.isoformat()
        rec = self.records.get((emp["emp_no"], key))
        if emp["employment_date"] and key < str(emp["employment_date"])[:10]:
            return ""
        if rec and rec["time_in"]:
            if not self.working(d) or key in self.holidays:
                return "Present"
            return "Late" if rec["time_in"] > self.late_after else "Present"
        if (emp["emp_no"], key) in self.leave:
            return "Leave"
        if key in self.holidays:
            return "Holiday"
        if not self.working(d):
            return "Weekend"
        if d < self.today:
            return "Absent"
        if d == self.today:
            return "Not in yet"
        return ""


def _hours(rec) -> float | None:
    if not rec or not rec["time_in"] or not rec["time_out"]:
        return None
    a, b = (datetime.strptime(rec[k], "%H:%M") for k in ("time_in", "time_out"))
    return round(max((b - a).total_seconds(), 0) / 3600, 2)


# ------------------------------------------------------------------ staff
@bp.route("/", methods=["GET", "POST"])
@login_required
def mine():
    me = g.get("me")
    if not me:
        if _admin():
            return redirect(url_for("attendance.register"))
        abort(403, "This login is not linked to a staff record in this company.")
    db = get_db()
    today = date.today().isoformat()
    rec = one("SELECT * FROM attendance WHERE emp_no = ? AND day = ?", (me["emp_no"], today))
    if request.method == "POST":
        now = datetime.now().strftime("%H:%M")
        action = request.form.get("action")
        if action == "in" and not (rec and rec["time_in"]):
            db.execute("INSERT INTO attendance (emp_no, day, time_in, source) VALUES (?,?,?,'Self') "
                       "ON CONFLICT (emp_no, day) DO UPDATE SET time_in = excluded.time_in", (me["emp_no"], today, now))
            audit("Clock in", now, emp_no=me["emp_no"])
            flash(f"Clocked in at {now}.", "ok")
        elif action == "out" and rec and rec["time_in"]:
            db.execute("UPDATE attendance SET time_out = ? WHERE id = ?", (now, rec["id"]))
            audit("Clock out", now, emp_no=me["emp_no"])
            flash(f"Clocked out at {now}.", "ok")
        db.commit()
        return redirect(url_for("attendance.mine"))
    first, last = _month(request.args.get("month"))
    cal = Calendar([me["emp_no"]], first, last)
    days = []
    d = first
    while d <= last:
        r = cal.records.get((me["emp_no"], d.isoformat()))
        days.append({"d": d, "rec": r, "status": cal.status(me, d), "hours": _hours(r),
                     "note": cal.leave.get((me["emp_no"], d.isoformat())) or cal.holidays.get(d.isoformat())})
        d += timedelta(days=1)
    counts = {k: sum(1 for x in days if x["status"] == k) for k in ("Present", "Late", "Absent", "Leave")}
    return render_template("attendance/mine.html", rec=rec, days=days, counts=counts, first=first, s=cal.s,
                           late_after=cal.late_after, prev=(first - timedelta(days=1)).strftime("%Y-%m"),
                           next=(last + timedelta(days=1)).strftime("%Y-%m"), now=datetime.now().strftime("%H:%M"))


def _day_rows(emps, day: date):
    cal = Calendar([e["emp_no"] for e in emps], day, day)
    rows = []
    for e in emps:
        r = cal.records.get((e["emp_no"], day.isoformat()))
        st = cal.status(e, day)
        if st in ("Present", "Late") and r and not r["time_out"] and day == date.today():
            st = "Clocked in" if st == "Present" else st
        rows.append({"e": e, "rec": r, "status": st, "note": cal.leave.get((e["emp_no"], day.isoformat())),
                     "hours": _hours(r)})
    return rows, cal


@bp.route("/team")
@login_required
def team():
    me = g.get("me")
    if not me or not g.get("my_team_count"):
        abort(403)
    day = _day(request.args.get("day"))
    emps = all_(f"SELECT e.*, {NAME} name FROM employees e WHERE e.manager_no = ? AND e.terminated = 0 "
                f"ORDER BY e.first_name", (me["emp_no"],))
    rows, cal = _day_rows(emps, day)
    return render_template("attendance/team.html", rows=rows, day=day, late_after=cal.late_after,
                           holiday=cal.holidays.get(day.isoformat()), classes=STATUS_CLASS)


def _day(arg) -> date:
    try:
        return date.fromisoformat(arg)
    except (TypeError, ValueError):
        return date.today()


# ------------------------------------------------------------------ HR
@bp.route("/register", methods=["GET", "POST"])
@requires("attendance_admin")
def register():
    db = get_db()
    day = _day(request.args.get("day") or request.form.get("day"))
    if request.method == "POST":
        action = request.form.get("action")
        if action == "settings":
            try:
                start, end = _hhmm(request.form.get("start_time")), _hhmm(request.form.get("end_time"))
                if not start or not end or end <= start:
                    raise ValueError("The day must end after it starts.")
                db.execute("UPDATE attendance_settings SET start_time = ?, end_time = ?, grace_minutes = ?, saturday = ? "
                           "WHERE id = 1", (start, end, max(0, request.form.get("grace_minutes", type=int) or 0),
                                            1 if request.form.get("saturday") else 0))
                audit("Attendance settings", f"{start} to {end}")
                flash("Working hours saved.", "ok")
            except ValueError as e:
                flash(str(e), "error")
        elif action == "save":
            changed = 0
            try:
                for emp_no in request.form.getlist("emp_no"):
                    t_in, t_out = _hhmm(request.form.get(f"in_{emp_no}")), _hhmm(request.form.get(f"out_{emp_no}"))
                    note = (request.form.get(f"note_{emp_no}") or "").strip() or None
                    old = one("SELECT * FROM attendance WHERE emp_no = ? AND day = ?", (emp_no, day.isoformat()))
                    if old and (old["time_in"], old["time_out"], old["note"]) == (t_in, t_out, note):
                        continue
                    if not old and not (t_in or t_out or note):
                        continue
                    if t_in and t_out and t_out < t_in:
                        raise ValueError(f"{emp_no}: the time out is before the time in.")
                    if old and not (t_in or t_out or note):
                        db.execute("DELETE FROM attendance WHERE id = ?", (old["id"],))
                    else:
                        db.execute("INSERT INTO attendance (emp_no, day, time_in, time_out, source, note, edited_by, edited_at) "
                                   "VALUES (?,?,?,?, 'HR', ?,?,?) ON CONFLICT (emp_no, day) DO UPDATE SET "
                                   "time_in = excluded.time_in, time_out = excluded.time_out, source = 'HR', "
                                   "note = excluded.note, edited_by = excluded.edited_by, edited_at = excluded.edited_at",
                                   (emp_no, day.isoformat(), t_in, t_out, note, _who(),
                                    datetime.now().strftime("%Y-%m-%d %H:%M")))
                    audit("Attendance correction", f"{day.isoformat()}: {t_in or '-'} to {t_out or '-'}", emp_no=emp_no)
                    changed += 1
                db.commit()
                flash(f"Saved {changed} change{'s' if changed != 1 else ''}.", "ok")
            except ValueError as e:
                db.rollback()
                flash(str(e), "error")
        db.commit()
        return redirect(url_for("attendance.register", day=day.isoformat(), dept=request.args.get("dept", "")))
    dept = request.args.get("dept", "")
    sql = f"SELECT e.*, {NAME} name, d.description dept FROM employees e LEFT JOIN departments d ON d.code = e.department WHERE e.terminated = 0"
    args: list = []
    if dept:
        sql += " AND e.department = ?"
        args.append(dept)
    emps = all_(sql + " ORDER BY e.first_name, e.surname", args)
    rows, cal = _day_rows(emps, day)
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"] or "-"] = counts.get(r["status"] or "-", 0) + 1
    return render_template("attendance/register.html", rows=rows, day=day, counts=counts, s=cal.s,
                           late_after=cal.late_after, holiday=cal.holidays.get(day.isoformat()), classes=STATUS_CLASS,
                           depts=all_("SELECT code, description FROM departments ORDER BY description"), dept=dept,
                           prev=(day - timedelta(days=1)).isoformat(), next=(day + timedelta(days=1)).isoformat())


@bp.route("/summary")
@requires("attendance_admin")
def summary():
    first, last = _month(request.args.get("month"))
    last_counted = min(last, date.today())
    emps = all_(f"SELECT e.*, {NAME} name, d.description dept FROM employees e "
                f"LEFT JOIN departments d ON d.code = e.department WHERE e.terminated = 0 ORDER BY e.first_name, e.surname")
    cal = Calendar([e["emp_no"] for e in emps], first, last)
    rows = []
    for e in emps:
        c = {"Present": 0, "Late": 0, "Absent": 0, "Leave": 0, "hours": 0.0}
        d = first
        while d <= last_counted:
            st = cal.status(e, d)
            if st in c:
                c[st] += 1
            h = _hours(cal.records.get((e["emp_no"], d.isoformat())))
            c["hours"] += h or 0
            d += timedelta(days=1)
        rows.append({"e": e, **c, "hours": round(c["hours"], 1)})
    working = sum(1 for i in range((last_counted - first).days + 1)
                  if cal.working(first + timedelta(days=i)) and (first + timedelta(days=i)).isoformat() not in cal.holidays) \
        if last_counted >= first else 0
    if request.args.get("format") == "csv":
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["Staff no", "Name", "Department", "Days present", "Of which late", "Absent", "On leave", "Hours"])
        for r in rows:
            w.writerow([r["e"]["emp_no"], r["e"]["name"].title(), r["e"]["dept"] or "", r["Present"] + r["Late"],
                        r["Late"], r["Absent"], r["Leave"], r["hours"]])
        return Response(out.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename=attendance-{first:%Y-%m}.csv"})
    return render_template("attendance/summary.html", rows=rows, first=first, working=working,
                           prev=(first - timedelta(days=1)).strftime("%Y-%m"),
                           next=(last + timedelta(days=1)).strftime("%Y-%m"))
