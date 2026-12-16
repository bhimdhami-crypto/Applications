"""Leave: staff apply online, their manager approves (then HR where the leave type needs it), HR keeps balances,
public holidays and leave types, and unpaid days go into the payroll."""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request, send_file,
                   session, url_for)
from werkzeug.utils import secure_filename

from . import leave_rules as rules
from .auth import login_required, requires
from .db import all_, audit, current_company, current_period, get_db, one, settings

bp = Blueprint("leave", __name__, url_prefix="/leave")

NAME = "TRIM(e.first_name || ' ' || COALESCE(e.middle_name || ' ', '') || e.surname)"
DOC_TYPES = {".pdf", ".jpg", ".jpeg", ".png"}
DOC_MAX = 5 * 1024 * 1024


@bp.app_template_filter("leave_status")
def leave_status(code):
    return rules.STATUS_LABELS.get(code, code)


@bp.app_template_filter("days")
def days_fmt(v):
    v = float(v or 0)
    return f"{v:g}"


def _is_admin() -> bool:
    return "leave_admin" in g.perms


def _kinds(active_only=True):
    return all_("SELECT * FROM leave_kinds " + ("WHERE active = 1 " if active_only else "") + "ORDER BY sort, code")


def _emp(emp_no):
    return one("SELECT * FROM employees WHERE emp_no = ?", (emp_no,))


def _request(req_id):
    r = one(f"SELECT r.*, k.name kind_name, k.needs_hr, k.document_after, {NAME} name, e.designation, "
            f"a.first_name || ' ' || a.surname approver_name FROM leave_requests r "
            f"JOIN leave_kinds k ON k.code = r.kind JOIN employees e ON e.emp_no = r.emp_no "
            f"LEFT JOIN employees a ON a.emp_no = r.approver_no WHERE r.id = ?", (req_id,))
    if not r:
        abort(404)
    return r


def _can_see(r) -> bool:
    me = g.get("me")
    return _is_admin() or (me and me["emp_no"] in (r["emp_no"], r["approver_no"]))


def _who() -> str:
    return session.get("user_name") or (g.user["name"] if g.user else "")


def _save_document(req_id: int, f) -> str | None:
    """Store an uploaded sick note or other document; returns its stored name, or flashes why not."""
    if not f or not f.filename:
        return None
    ext = Path(f.filename).suffix.lower()
    if ext not in DOC_TYPES:
        flash("The document must be a PDF, JPG or PNG file.", "error")
        return None
    f.stream.seek(0, 2)
    size = f.stream.tell()
    f.stream.seek(0)
    if size > DOC_MAX:
        flash("The document is larger than 5 MB.", "error")
        return None
    folder = Path(current_app.instance_path) / "uploads" / "leave" / current_company()["code"]
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{req_id}_{secure_filename(f.filename) or 'document' + ext}"
    f.save(folder / name)
    return name


def validate(emp, kind, start: date | None, end: date | None, half: bool, override=False, ignore_id=None):
    """Work out the days and check the request against the rules. Returns (days, error)."""
    if not kind or not kind["active"]:
        return 0, "Choose a leave type."
    if not start or not end:
        return 0, "Enter the first and last day of leave."
    if end < start:
        return 0, "The last day is before the first day."
    if not rules.kind_applies(kind, emp):
        return 0, f"{kind['name']} does not apply to this staff member."
    if half and start != end:
        return 0, "A half day must start and end on the same date."
    counted = rules.counted_days(get_db(), start, end, kind, rules.scheme_for(get_db(), emp))
    days = 0.5 if half and counted else float(len(counted))
    if not days:
        return 0, "Those dates are all weekends or public holidays."
    clash = one("SELECT id, start_date, end_date FROM leave_requests WHERE emp_no = ? AND status IN (?,?,?) "
                "AND start_date <= ? AND end_date >= ? AND id IS NOT ?",
                (emp["emp_no"], *rules.LIVE, end.isoformat(), start.isoformat(), ignore_id))
    if clash:
        return 0, f"This overlaps leave already asked for ({clash['start_date']} to {clash['end_date']})."
    if kind["max_per_request"] and days > kind["max_per_request"] and not override:
        return 0, f"{kind['name']} is at most {kind['max_per_request']:g} days at a time."
    bal = rules.balance(get_db(), kind, emp, start.year)
    if days > bal["available"] and not override:
        return 0, f"Only {bal['available']:g} days of {kind['name'].lower()} are left for {start.year}; this asks for {days:g}."
    return days, None


def _first_status(emp, kind) -> tuple[str, str | None]:
    mgr = emp["manager_no"]
    if mgr and one("SELECT 1 FROM employees WHERE emp_no = ? AND terminated = 0", (mgr,)):
        return "PENDING_MANAGER", mgr
    return "PENDING_HR", None


# ------------------------------------------------------------------ staff: my leave
@bp.route("/", methods=["GET", "POST"])
@login_required
def mine():
    me = g.get("me")
    if not me:
        if _is_admin():
            return redirect(url_for("leave.requests"))
        abort(403, "This login is not linked to a staff record in this company.")
    db = get_db()
    year = request.args.get("year", type=int) or date.today().year
    if request.method == "POST":
        action = request.form.get("action")
        if action == "apply":
            kind = one("SELECT * FROM leave_kinds WHERE code = ?", (request.form.get("kind"),))
            start, end = rules.parse(request.form.get("start_date")), rules.parse(request.form.get("end_date"))
            half = bool(request.form.get("half_day"))
            days, err = validate(me, kind, start, end, half)
            doc = request.files.get("document")
            if not err and kind["document_after"] and days > kind["document_after"] and not (doc and doc.filename):
                err = f"Attach a document (for example a doctor's note) for {kind['name'].lower()} longer than {kind['document_after']:g} days."
            if err:
                flash(err, "error")
                return redirect(url_for("leave.mine"))
            status, approver = _first_status(me, kind)
            cur = db.execute("INSERT INTO leave_requests (emp_no, kind, start_date, end_date, days, reason, relief_emp, "
                             "status, approver_no, created_by) VALUES (?,?,?,?,?,?,?,?,?,?)",
                             (me["emp_no"], kind["code"], start.isoformat(), end.isoformat(), days,
                              (request.form.get("reason") or "").strip() or None,
                              request.form.get("relief_emp") or None, status, approver, _who()))
            name = _save_document(cur.lastrowid, doc)
            if name:
                db.execute("UPDATE leave_requests SET document = ? WHERE id = ?", (name, cur.lastrowid))
            audit("Apply for leave", f"{kind['code']} {start}..{end} ({days:g} days)", emp_no=me["emp_no"])
            db.commit()
            flash(f"Your request for {days:g} days is sent to "
                  f"{'your manager' if status == 'PENDING_MANAGER' else 'HR'}.", "ok")
        elif action == "cancel":
            r = _request(request.form.get("id", type=int))
            if r["emp_no"] != me["emp_no"] or r["status"] not in rules.LIVE:
                abort(403)
            if r["status"] == "APPROVED" and r["start_date"] <= date.today().isoformat():
                flash("Leave that has started can only be cancelled by HR.", "error")
            else:
                db.execute("UPDATE leave_requests SET status = 'CANCELLED' WHERE id = ?", (r["id"],))
                audit("Cancel leave", f"request {r['id']}", emp_no=me["emp_no"])
                db.commit()
                flash("Cancelled.", "ok")
        return redirect(url_for("leave.mine"))
    kinds = [k for k in _kinds() if rules.kind_applies(k, me)]
    reqs = all_("SELECT r.*, k.name kind_name FROM leave_requests r JOIN leave_kinds k ON k.code = r.kind "
                "WHERE r.emp_no = ? ORDER BY r.start_date DESC LIMIT 100", (me["emp_no"],))
    colleagues = all_(f"SELECT e.emp_no, {NAME} name FROM employees e WHERE e.terminated = 0 AND e.emp_no <> ? "
                      f"AND (e.manager_no = ? OR e.emp_no = ? OR (e.manager_no IS NOT NULL AND e.manager_no = ?)) "
                      f"ORDER BY e.first_name", (me["emp_no"], me["emp_no"], me["manager_no"] or "", me["manager_no"] or ""))
    return render_template("leave/mine.html", balances=rules.balances(get_db(), me, year), year=year, kinds=kinds,
                           reqs=reqs, colleagues=colleagues, today=date.today().isoformat(),
                           approver=_emp(me["manager_no"]) if me["manager_no"] else None)


@bp.route("/count")
@login_required
def count():
    """How many days a request would use (for the apply form)."""
    emp = _emp(request.args.get("emp_no")) if _is_admin() and request.args.get("emp_no") else g.get("me")
    kind = one("SELECT * FROM leave_kinds WHERE code = ?", (request.args.get("kind"),))
    start, end = rules.parse(request.args.get("start")), rules.parse(request.args.get("end"))
    if not emp or not kind or not start or not end or end < start:
        return {"days": None}
    n = len(rules.counted_days(get_db(), start, end, kind, rules.scheme_for(get_db(), emp)))
    bal = rules.balance(get_db(), kind, emp, start.year)
    return {"days": 0.5 if request.args.get("half") and n else n, "available": bal["available"]}


@bp.route("/document/<int:req_id>")
@login_required
def document(req_id):
    r = _request(req_id)
    if not _can_see(r) or not r["document"]:
        abort(404)
    path = Path(current_app.instance_path) / "uploads" / "leave" / current_company()["code"] / r["document"]
    if not path.is_file():
        abort(404)
    return send_file(path, download_name=r["document"].split("_", 1)[-1])


# ------------------------------------------------------------------ approvals
def _decide(r, approve: bool, note: str):
    """Record a manager's or HR's decision on a request."""
    db = get_db()
    me = g.get("me")
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    is_manager = r["status"] == "PENDING_MANAGER" and me and me["emp_no"] == r["approver_no"]
    if r["status"] not in rules.PENDING or not (is_manager or _is_admin()):
        abort(403)
    if is_manager and r["status"] == "PENDING_MANAGER":
        nxt = ("PENDING_HR" if r["needs_hr"] else "APPROVED") if approve else "DECLINED"
        db.execute("UPDATE leave_requests SET status = ?, manager_by = ?, manager_at = ?, manager_note = ? WHERE id = ?",
                   (nxt, _who(), now, note or None, r["id"]))
    else:   # HR decides, at either stage
        nxt = "APPROVED" if approve else "DECLINED"
        db.execute("UPDATE leave_requests SET status = ?, hr_by = ?, hr_at = ?, hr_note = ? WHERE id = ?",
                   (nxt, _who(), now, note or None, r["id"]))
    audit("Approve leave" if approve else "Decline leave", f"request {r['id']} -> {nxt}", emp_no=r["emp_no"])
    db.commit()
    return nxt


@bp.route("/approvals", methods=["GET", "POST"])
@login_required
def approvals():
    me = g.get("me")
    if not me and not _is_admin():
        abort(403)
    if request.method == "POST":
        r = _request(request.form.get("id", type=int))
        if request.form.get("action") == "decline" and not (request.form.get("note") or "").strip():
            flash("Say why the request is declined.", "error")
        else:
            nxt = _decide(r, request.form.get("action") == "approve", (request.form.get("note") or "").strip())
            flash(f"{r['name'].title()}: {rules.STATUS_LABELS[nxt].lower()}.", "ok")
        return redirect(url_for("leave.approvals"))
    clauses, args = [], []
    if me:
        clauses.append("(r.status = 'PENDING_MANAGER' AND r.approver_no = ?)")
        args.append(me["emp_no"])
    if _is_admin():
        clauses.append("r.status IN ('PENDING_HR', 'PENDING_MANAGER')")
    rows = all_(f"SELECT r.*, k.name kind_name, {NAME} name, e.designation, "
                f"a.first_name || ' ' || a.surname approver_name FROM leave_requests r "
                f"JOIN leave_kinds k ON k.code = r.kind JOIN employees e ON e.emp_no = r.emp_no "
                f"LEFT JOIN employees a ON a.emp_no = r.approver_no "
                f"WHERE {' OR '.join(clauses)} ORDER BY r.start_date", args)
    # balance left for each request's year, so the approver sees it next to the request
    out = []
    for r in rows:
        k = one("SELECT * FROM leave_kinds WHERE code = ?", (r["kind"],))
        bal = rules.balance(get_db(), k, _emp(r["emp_no"]), int(r["start_date"][:4]))
        out.append({"r": r, "left": bal["available"] + r["days"],
                    "mine": bool(me and r["status"] == "PENDING_MANAGER" and r["approver_no"] == me["emp_no"])})
    return render_template("leave/approvals.html", rows=out, admin=_is_admin())


# ------------------------------------------------------------------ calendar
@bp.route("/calendar")
@login_required
def team_calendar():
    me = g.get("me")
    month = request.args.get("month") or date.today().strftime("%Y-%m")
    try:
        y, m = int(month[:4]), int(month[5:7])
        first = date(y, m, 1)
    except ValueError:
        abort(404)
    ndays = calendar.monthrange(y, m)[1]
    last = date(y, m, ndays)
    division = request.args.get("division") or ""
    if _is_admin():
        sql = f"SELECT e.emp_no, {NAME} name, e.designation FROM employees e WHERE e.terminated = 0"
        args: list = []
        if division:
            sql += " AND e.division = ?"
            args.append(division)
        people = all_(sql + " ORDER BY e.first_name", args)
    elif me:
        people = all_(f"SELECT e.emp_no, {NAME} name, e.designation FROM employees e WHERE e.terminated = 0 AND "
                      f"(e.emp_no = ? OR e.manager_no = ? OR (? <> '' AND (e.manager_no = ? OR e.emp_no = ?))) "
                      f"ORDER BY e.first_name",
                      (me["emp_no"], me["emp_no"], me["manager_no"] or "", me["manager_no"] or "",
                       me["manager_no"] or ""))
    else:
        abort(403)
    ids = [p["emp_no"] for p in people]
    # Managers and HR see the leave type; colleagues see only that someone is away.
    team_of_me = {p["emp_no"] for p in all_("SELECT emp_no FROM employees WHERE manager_no = ?",
                                            (me["emp_no"] if me else "",))}
    letters: dict[str, str] = {}      # a distinct letter for each leave type, for the legend
    for k in _kinds(False):
        letters[k["code"]] = next((ch for ch in (k["name"] + k["code"] + "XYZ").upper()
                                   if ch.isalpha() and ch not in letters.values()), "?")
    cells: dict[str, dict[int, dict]] = {i: {} for i in ids}
    if ids:
        reqs = all_(f"SELECT r.*, k.name kind_name, k.count_mode FROM leave_requests r JOIN leave_kinds k ON k.code = r.kind "
                    f"WHERE r.status IN ('APPROVED','PENDING_MANAGER','PENDING_HR') AND r.start_date <= ? AND r.end_date >= ? "
                    f"AND r.emp_no IN ({','.join('?' * len(ids))})", (last.isoformat(), first.isoformat(), *ids))
        for r in reqs:
            show = _is_admin() or (me and (r["emp_no"] == me["emp_no"] or r["emp_no"] in team_of_me))
            s, e = max(rules.parse(r["start_date"]), first), min(rules.parse(r["end_date"]), last)
            for i in range((e - s).days + 1):
                d = s + timedelta(days=i)
                cells[r["emp_no"]][d.day] = {"pending": r["status"] != "APPROVED",
                                             "label": r["kind_name"] if show else "On leave",
                                             "code": letters.get(r["kind"], "?") if show else "•"}
    hol = {rules.parse(h["holiday_date"]).day: h["name"] for h in all_(
        "SELECT * FROM public_holidays WHERE holiday_date BETWEEN ? AND ?", (first.isoformat(), last.isoformat()))}
    days = [{"d": d, "dow": "MTWTFSS"[date(y, m, d).weekday()], "weekend": date(y, m, d).weekday() >= 5,
             "holiday": hol.get(d)} for d in range(1, ndays + 1)]
    prev_m = (first - timedelta(days=1)).strftime("%Y-%m")
    next_m = (last + timedelta(days=1)).strftime("%Y-%m")
    divisions = [r[0] for r in all_("SELECT DISTINCT division FROM employees WHERE division IS NOT NULL AND terminated = 0 "
                                    "ORDER BY division")] if _is_admin() else []
    return render_template("leave/calendar.html", people=people, cells=cells, days=days, month=month,
                           title=f"{calendar.month_name[m]} {y}", prev_m=prev_m, next_m=next_m,
                           divisions=divisions, division=division, holidays=hol,
                           legend=[(letters[k["code"]], k["name"]) for k in _kinds()])


# ------------------------------------------------------------------ HR: all requests, record leave
@bp.route("/requests", methods=["GET", "POST"])
@requires("leave_admin")
def requests():
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "record":
            emp = _emp(request.form.get("emp_no"))
            kind = one("SELECT * FROM leave_kinds WHERE code = ?", (request.form.get("kind"),))
            if not emp:
                flash("Choose the staff member.", "error")
                return redirect(url_for("leave.requests"))
            start, end = rules.parse(request.form.get("start_date")), rules.parse(request.form.get("end_date"))
            days, err = validate(emp, kind, start, end, bool(request.form.get("half_day")),
                                 override=bool(request.form.get("override")))
            if err:
                flash(err, "error")
                return redirect(url_for("leave.requests"))
            now = datetime.now().strftime("%Y-%m-%d %H:%M")
            cur = db.execute("INSERT INTO leave_requests (emp_no, kind, start_date, end_date, days, reason, status, "
                             "approver_no, hr_by, hr_at, hr_note, created_by) VALUES (?,?,?,?,?,?,'APPROVED',?,?,?,?,?)",
                             (emp["emp_no"], kind["code"], start.isoformat(), end.isoformat(), days,
                              (request.form.get("reason") or "").strip() or None, emp["manager_no"], _who(), now,
                              "Recorded by HR", _who()))
            name = _save_document(cur.lastrowid, request.files.get("document"))
            if name:
                db.execute("UPDATE leave_requests SET document = ? WHERE id = ?", (name, cur.lastrowid))
            audit("Record leave", f"{kind['code']} {start}..{end} ({days:g} days)", emp_no=emp["emp_no"])
            db.commit()
            flash(f"Recorded {days:g} days of {kind['name'].lower()} for {emp['first_name'].title()}.", "ok")
        elif action == "cancel":
            r = _request(request.form.get("id", type=int))
            if r["status"] in rules.LIVE:
                db.execute("UPDATE leave_requests SET status = 'CANCELLED', hr_by = ?, hr_at = ?, hr_note = ? "
                           "WHERE id = ?", (_who(), datetime.now().strftime("%Y-%m-%d %H:%M"),
                                            (request.form.get("note") or "").strip() or "Cancelled by HR", r["id"]))
                audit("Cancel leave", f"request {r['id']}", emp_no=r["emp_no"])
                db.commit()
                flash("Cancelled.", "ok")
        return redirect(request.full_path if request.args else url_for("leave.requests"))
    status = request.args.get("status", "")
    kind = request.args.get("kind", "")
    year = request.args.get("year", type=int) or date.today().year
    q = (request.args.get("q") or "").strip()
    sql = (f"SELECT r.*, k.name kind_name, {NAME} name, e.division FROM leave_requests r "
           f"JOIN leave_kinds k ON k.code = r.kind JOIN employees e ON e.emp_no = r.emp_no "
           f"WHERE substr(r.start_date, 1, 4) = ?")
    args: list = [str(year)]
    if status == "PENDING":
        sql += " AND r.status IN ('PENDING_MANAGER','PENDING_HR')"
    elif status:
        sql += " AND r.status = ?"
        args.append(status)
    if kind:
        sql += " AND r.kind = ?"
        args.append(kind)
    if q:
        sql += f" AND (r.emp_no LIKE ? OR {NAME} LIKE ?)"
        args += [f"%{q}%", f"%{q}%"]
    rows = all_(sql + " ORDER BY r.start_date DESC LIMIT 500", args)
    staff = all_(f"SELECT e.emp_no, {NAME} name FROM employees e WHERE e.terminated = 0 ORDER BY e.first_name")
    today = date.today().isoformat()
    away = all_(f"SELECT r.*, k.name kind_name, {NAME} name FROM leave_requests r JOIN leave_kinds k ON k.code = r.kind "
                f"JOIN employees e ON e.emp_no = r.emp_no WHERE r.status = 'APPROVED' AND r.start_date <= ? "
                f"AND r.end_date >= ? ORDER BY e.first_name", (today, today))
    return render_template("leave/requests.html", rows=rows, kinds=_kinds(False), staff=staff, status=status,
                           kind=kind, year=year, q=q, statuses=rules.STATUS_LABELS, away=away)


# ------------------------------------------------------------------ HR: balances and adjustments
@bp.route("/balances", methods=["GET", "POST"])
@requires("leave_admin")
def balances():
    db = get_db()
    year = request.args.get("year", type=int) or date.today().year
    if request.method == "POST":
        emp = _emp(request.form.get("emp_no"))
        kind = one("SELECT * FROM leave_kinds WHERE code = ?", (request.form.get("kind"),))
        try:
            days = float((request.form.get("days") or "").replace(",", ""))
        except ValueError:
            days = 0
        reason = (request.form.get("reason") or "").strip()
        y = request.form.get("year", type=int) or year
        if not emp or not kind or not days or not reason:
            flash("Choose the staff member and leave type, and enter the days (minus to take away) and a reason.", "error")
        else:
            db.execute("INSERT INTO leave_adjustments (emp_no, kind, year, days, reason, by_user) VALUES (?,?,?,?,?,?)",
                       (emp["emp_no"], kind["code"], y, days, reason, _who()))
            audit("Adjust leave balance", f"{kind['code']} {y} {days:+g}: {reason}", emp_no=emp["emp_no"])
            db.commit()
            flash(f"{emp['first_name'].title()}: {days:+g} days of {kind['name'].lower()} for {y}.", "ok")
        return redirect(url_for("leave.balances", year=y, q=request.args.get("q", "")))
    q = (request.args.get("q") or "").strip()
    kinds = [k for k in _kinds() if k["annual"] or k["half_pay_days"] or k["code"] in ("SICK",)]
    sql = f"SELECT e.*, {NAME} name FROM employees e WHERE e.terminated = 0"
    args: list = []
    if q:
        sql += f" AND (e.emp_no LIKE ? OR {NAME} LIKE ? OR e.division LIKE ?)"
        args = [f"%{q}%"] * 3
    staff = all_(sql + " ORDER BY e.first_name", args)
    rows = [{"emp": e, "b": {k["code"]: rules.balance(db, k, e, year) for k in kinds}} for e in staff]
    adjustments = all_(f"SELECT a.*, {NAME} name, k.name kind_name FROM leave_adjustments a "
                       f"JOIN employees e ON e.emp_no = a.emp_no LEFT JOIN leave_kinds k ON k.code = a.kind "
                       f"WHERE a.year = ? ORDER BY a.id DESC LIMIT 50", (year,))
    return render_template("leave/balances.html", rows=rows, kinds=kinds, all_kinds=_kinds(), year=year, q=q,
                           adjustments=adjustments,
                           staff=all_(f"SELECT e.emp_no, {NAME} name FROM employees e WHERE e.terminated = 0 "
                                      f"ORDER BY e.first_name"))


@bp.route("/staff/<emp_no>")
@requires("leave_admin")
def staff(emp_no):
    emp = one(f"SELECT e.*, {NAME} name FROM employees e WHERE e.emp_no = ?", (emp_no,))
    if not emp:
        abort(404)
    year = request.args.get("year", type=int) or date.today().year
    reqs = all_("SELECT r.*, k.name kind_name FROM leave_requests r JOIN leave_kinds k ON k.code = r.kind "
                "WHERE r.emp_no = ? ORDER BY r.start_date DESC", (emp_no,))
    adj = all_("SELECT a.*, k.name kind_name FROM leave_adjustments a LEFT JOIN leave_kinds k ON k.code = a.kind "
               "WHERE a.emp_no = ? ORDER BY a.year DESC, a.id DESC", (emp_no,))
    return render_template("leave/staff.html", emp=emp, year=year, balances=rules.balances(get_db(), emp, year),
                           reqs=reqs, adj=adj)


# ------------------------------------------------------------------ HR: public holidays
@bp.route("/holidays", methods=["GET", "POST"])
@requires("leave_admin")
def holidays():
    db = get_db()
    year = request.args.get("year", type=int) or date.today().year
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add":
            d = rules.parse(request.form.get("holiday_date"))
            name = (request.form.get("name") or "").strip()
            if not d or not name:
                flash("Enter the date and the holiday's name.", "error")
            else:
                db.execute("INSERT OR REPLACE INTO public_holidays VALUES (?,?)", (d.isoformat(), name))
                audit("Add public holiday", f"{d} {name}")
                year = d.year
        elif action == "delete":
            db.execute("DELETE FROM public_holidays WHERE holiday_date = ?", (request.form.get("holiday_date"),))
            audit("Remove public holiday", request.form.get("holiday_date") or "")
        elif action == "generate":
            y = request.form.get("year", type=int) or year
            n = 0
            for d, name in rules.kenya_holidays(y):
                n += db.execute("INSERT OR IGNORE INTO public_holidays VALUES (?,?)", (d, name)).rowcount
            audit("Add Kenyan public holidays", str(y))
            flash(f"Added {n} holidays for {y}. Check Idd-ul-Fitr against the Gazette notice.", "ok")
            year = y
        db.commit()
        return redirect(url_for("leave.holidays", year=year))
    rows = all_("SELECT * FROM public_holidays WHERE substr(holiday_date, 1, 4) = ? ORDER BY holiday_date", (str(year),))
    years = [int(r[0]) for r in all_("SELECT DISTINCT substr(holiday_date, 1, 4) FROM public_holidays ORDER BY 1")]
    return render_template("leave/holidays.html", rows=rows, year=year, years=years,
                           dow=lambda s: calendar.day_name[rules.parse(s).weekday()])


# ------------------------------------------------------------------ HR: unpaid leave into payroll
def _cut_rows(period: str, divisor: float):
    s = settings()
    out = []
    for emp in all_("SELECT * FROM employees WHERE terminated = 0 ORDER BY emp_no"):
        cuts = rules.pay_cuts(get_db(), emp, period)
        if not cuts:
            continue
        basic = one("SELECT SUM(amount) a FROM transactions WHERE emp_no = ? AND period = ? AND ed_no = 1",
                    (emp["emp_no"], period))["a"] or 0
        cut_days = sum(c["cut_days"] for c in cuts)
        hours = emp["monthly_hours"] or s["monthly_hrs"] or 195
        out.append({"emp": emp, "cuts": cuts, "days": cut_days, "basic": basic,
                    "amount": round(basic / divisor * cut_days, 2) if divisor else 0,
                    "units": round(hours / divisor * cut_days, 4) if divisor else 0})
    return out


@bp.route("/payroll", methods=["GET", "POST"])
@requires("leave_admin")
def payroll():
    db = get_db()
    period = current_period()
    cfg = one("SELECT * FROM leave_settings WHERE id = 1")
    eds = all_("SELECT * FROM ed_types WHERE category = 'E' AND input_type IN ('K','H') AND constant = 0 ORDER BY ed_no")
    if request.method == "POST":
        ed_no = request.form.get("deduction_ed", type=int)
        divisor = request.form.get("days_divisor", type=float) or 22
        if request.form.get("action") == "create_ed":
            ed_no = (one("SELECT MAX(ed_no) m FROM ed_types")["m"] or 0) + 1
            db.execute("INSERT INTO ed_types (ed_no, description, category, input_type, taxable, constant, ratio) "
                       "VALUES (?, 'Unpaid leave', 'E', 'K', 1, 0, 1)", (ed_no,))
            audit("Add ED for unpaid leave", str(ed_no))
            flash(f"Added ED {ed_no} 'Unpaid leave' (an earning entered as a minus amount, so it lowers gross and taxable pay).", "ok")
        db.execute("UPDATE leave_settings SET deduction_ed = ?, days_divisor = ? WHERE id = 1", (ed_no, divisor))
        if request.form.get("action") == "post":
            ed = one("SELECT * FROM ed_types WHERE ed_no = ?", (ed_no,))
            if not ed or ed["category"] != "E":
                flash("Choose the earning the leave days are taken off with.", "error")
                db.commit()
                return redirect(url_for("leave.payroll"))
            before = {r["emp_no"] for r in all_("SELECT DISTINCT emp_no FROM leave_payroll WHERE period = ? AND ed_no = ?",
                                                (period, ed_no))}
            db.execute("DELETE FROM leave_payroll WHERE period = ?", (period,))
            rows = _cut_rows(period, divisor)
            posted = set()
            for row in rows:
                e = row["emp"]
                if ed["input_type"] == "K":
                    amount, units = -row["amount"], 0.0
                else:    # hours x hourly rate x ratio: choose hours so the value comes to minus the day rate
                    ratio = ed["ratio"] or 1
                    amount, units = 0.0, round(-row["units"] / ratio, 4)
                old = one("SELECT id FROM transactions WHERE emp_no = ? AND period = ? AND ed_no = ?",
                          (e["emp_no"], period, ed_no))
                if old:
                    db.execute("UPDATE transactions SET amount = ?, units = ?, constant = 0 WHERE id = ?",
                               (amount, units, old["id"]))
                else:
                    db.execute("INSERT INTO transactions (emp_no, period, ed_no, amount, units, balance, constant) "
                               "VALUES (?,?,?,?,?,0,0)", (e["emp_no"], period, ed_no, amount, units))
                for c in row["cuts"]:
                    db.execute("INSERT INTO leave_payroll (period, emp_no, request_id, days, pay_factor, amount, ed_no) "
                               "VALUES (?,?,?,?,?,?,?)", (period, e["emp_no"], c["request"]["id"], c["cut_days"],
                                                          0 if c["request"]["paid"] == 0 else 0.5,
                                                          round(row["basic"] / divisor * c["cut_days"], 2), ed_no))
                posted.add(e["emp_no"])
            for emp_no in before - posted:      # leave cancelled since the last posting
                db.execute("DELETE FROM transactions WHERE emp_no = ? AND period = ? AND ed_no = ?", (emp_no, period, ed_no))
            audit("Post leave to payroll", f"{period}: {len(posted)} staff")
            flash(f"Posted {len(posted)} staff to {period}. Run the payroll again to see it on their payslips.", "ok")
        db.commit()
        return redirect(url_for("leave.payroll"))
    divisor = cfg["days_divisor"] or 22
    rows = _cut_rows(period, divisor)
    posted = {r["emp_no"]: r["amount"] for r in all_(
        "SELECT emp_no, SUM(amount) amount FROM leave_payroll WHERE period = ? GROUP BY emp_no", (period,))}
    return render_template("leave/payroll.html", rows=rows, period=period, cfg=cfg, eds=eds, posted=posted,
                           divisor=divisor)
