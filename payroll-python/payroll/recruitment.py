"""Recruitment: a manager asks for a post, HR opens it as a vacancy, candidates move through the hiring stages,
interviews are scored, an offer is made and the person hired becomes a staff record with an onboarding checklist.
Staff see open internal vacancies on a jobs board, where they can apply or refer someone."""
from __future__ import annotations

import shutil
from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request, send_file,
                   session, url_for)
from werkzeug.utils import secure_filename

from .auth import login_required, requires
from .db import all_, audit, current_company, get_db, one

bp = Blueprint("recruitment", __name__, url_prefix="/recruitment")

NAME = "TRIM(e.first_name || ' ' || COALESCE(e.middle_name || ' ', '') || e.surname)"
VACANCY_STATUS = {"PENDING": "Waiting for HR", "OPEN": "Open", "ON_HOLD": "On hold", "FILLED": "Filled",
                  "CLOSED": "Closed", "DECLINED": "Declined"}
STAGES = {"APPLIED": "Applied", "SCREENING": "Screening", "SHORTLISTED": "Shortlisted", "INTERVIEW": "Interview",
          "OFFER": "Offer", "HIRED": "Hired", "REJECTED": "Not taken", "WITHDRAWN": "Withdrew"}
PIPELINE = ["APPLIED", "SCREENING", "SHORTLISTED", "INTERVIEW", "OFFER", "HIRED"]
SOURCES = ["Advert", "Referral", "Internal", "Agency", "Walk-in", "Other"]
MODES = ["In person", "Phone", "Video"]
RECOMMEND = ["Hire", "Maybe", "Do not hire"]
FILE_TYPES = {".pdf", ".doc", ".docx", ".jpg", ".jpeg", ".png"}
MAX_BYTES = 10 * 1024 * 1024
ONBOARDING = [  # task, owner, days after the start date it is due (negative: before)
    ("Signed offer letter and employment contract on file", "HR", -3),
    ("Copies of ID, KRA PIN, NSSF and SHA cards, and academic certificates", "HR", 0),
    ("Bank details and pay set up for the first payroll", "HR", 0),
    ("Staff login created for self-service", "HR", 0),
    ("Work email, computer and system access ready", "IT", 0),
    ("Desk, ID badge and office access", "Admin", 0),
    ("Welcome and introduction to the team", "Manager", 0),
    ("Company policies read and signed", "HR", 5),
    ("Job description and first goals agreed", "Manager", 14),
    ("Probation review", "Manager", 90),
]


@bp.app_template_filter("vacancy_status")
def vacancy_status(code):
    return VACANCY_STATUS.get(code, code)


@bp.app_template_filter("stage")
def stage_name(code):
    return STAGES.get(code, code)


def _admin() -> bool:
    return "recruitment_admin" in g.perms


def _who() -> str:
    me = g.get("me")
    return f"{me['first_name']} {me['surname']}".title() if me else (session.get("user_name") or "")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _folder() -> Path:
    p = Path(current_app.config["UPLOAD_DIR"]) / "recruitment" / current_company()["code"]
    p.mkdir(parents=True, exist_ok=True)
    return p


def _save_cv(f) -> tuple[str, str] | None | bool:
    """Store an uploaded CV. Returns (file name, stored name), None when no file was sent, or False when refused."""
    if not f or not f.filename:
        return None
    ext = Path(f.filename).suffix.lower()
    if ext not in FILE_TYPES:
        flash("Upload the CV as a PDF, Word document or picture.", "error")
        return False
    f.stream.seek(0, 2)
    size = f.stream.tell()
    f.stream.seek(0)
    if size > MAX_BYTES:
        flash("The CV is larger than 10 MB.", "error")
        return False
    stored = f"cv_{uuid4().hex[:16]}{ext}"
    f.save(_folder() / stored)
    return secure_filename(f.filename) or f"cv{ext}", stored


def _vacancy(vid):
    v = one(f"SELECT v.*, d.description dept, {NAME} manager_name FROM vacancies v "
            f"LEFT JOIN departments d ON d.code = v.department LEFT JOIN employees e ON e.emp_no = v.hiring_manager "
            f"WHERE v.id = ?", (vid,))
    if not v:
        abort(404)
    return v


def _candidate(cid):
    c = one("SELECT c.*, v.title vacancy, v.hiring_manager, v.status vacancy_status FROM candidates c "
            "JOIN vacancies v ON v.id = c.vacancy_id WHERE c.id = ?", (cid,))
    if not c:
        abort(404)
    return c


def _is_manager_of(v) -> bool:
    me = g.get("me")
    return bool(me) and v["hiring_manager"] == me["emp_no"]


def _can_see(v) -> bool:
    return _admin() or _is_manager_of(v)


def _options():
    return {
        "departments": all_("SELECT code, description FROM departments ORDER BY description"),
        "sections": all_("SELECT code, description FROM sections ORDER BY description"),
        "positions": all_("SELECT code, description FROM positions ORDER BY description"),
        "grades": all_("SELECT code, description FROM grades ORDER BY code"),
        "managers": all_(f"SELECT e.emp_no, {NAME} name FROM employees e WHERE e.terminated = 0 ORDER BY e.first_name"),
        "leavers": all_(f"SELECT e.emp_no, {NAME} name FROM employees e WHERE e.terminated = 1 "
                        f"ORDER BY e.termination_date DESC LIMIT 200"),
        "categories": ["Permanent", "Management", "Casual/Contract"],
    }


VAC_FIELDS = ["title", "department", "section", "position", "grade", "category", "openings", "reason", "replaces",
              "salary_min", "salary_max", "location", "description", "requirements", "justification",
              "closing_date", "hiring_manager"]


def _vacancy_form() -> tuple[dict, list[str]]:
    f = request.form
    vals = {k: (f.get(k) or "").strip() or None for k in VAC_FIELDS}
    problems = []
    if not vals["title"]:
        problems.append("Enter the job title.")
    try:
        vals["openings"] = max(1, int(vals["openings"] or 1))
        for k in ("salary_min", "salary_max"):
            vals[k] = float(vals[k].replace(",", "")) if vals[k] else None
    except ValueError:
        problems.append("Openings and salary must be numbers.")
    if vals.get("salary_min") and vals.get("salary_max") and vals["salary_min"] > vals["salary_max"]:
        problems.append("The lowest salary is above the highest.")
    vals["category"] = vals["category"] or "Permanent"
    vals["reason"] = vals["reason"] if vals["reason"] in ("New post", "Replacement") else "New post"
    if vals["reason"] != "Replacement":
        vals["replaces"] = None
    vals["internal"] = 1 if f.get("internal") else 0
    return vals, problems


# ------------------------------------------------------------------ staff: jobs board, referrals
@bp.route("/jobs", methods=["GET", "POST"])
@login_required
def jobs():
    me = g.get("me")
    db = get_db()
    if request.method == "POST":
        if not me:
            abort(403, "This login is not linked to a staff record in this company.")
        v = _vacancy(request.form.get("vacancy_id", type=int))
        if v["status"] != "OPEN" or not v["internal"]:
            abort(400)
        action = request.form.get("action")
        cv = _save_cv(request.files.get("cv"))
        if cv is False:
            return redirect(url_for("recruitment.jobs"))
        cv_name, cv_stored = cv or (None, None)
        if action == "apply":
            if one("SELECT 1 FROM candidates WHERE vacancy_id = ? AND emp_no = ? AND stage NOT IN ('WITHDRAWN')",
                   (v["id"], me["emp_no"])):
                flash("You have already applied for this job.", "error")
                return redirect(url_for("recruitment.jobs"))
            db.execute("INSERT INTO candidates (vacancy_id, first_name, surname, email, phone, sex, source, emp_no, "
                       "current_employer, notes, cv_name, cv_stored, created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (v["id"], me["first_name"].title(), me["surname"].title(), me["official_email"] or me["email"],
                        me["mobile"], me["sex"], "Internal", me["emp_no"], current_company()["name"] or "This company",
                        (request.form.get("note") or "").strip() or None, cv_name, cv_stored, _who()))
            audit("Apply for job", v["title"], emp_no=me["emp_no"])
            flash(f"Your application for {v['title']} is sent to HR.", "ok")
        elif action == "refer":
            first, surname = (request.form.get("first_name") or "").strip(), (request.form.get("surname") or "").strip()
            if not first or not surname or not (request.form.get("phone") or request.form.get("email")):
                flash("Give the person's name and a phone number or email.", "error")
                return redirect(url_for("recruitment.jobs"))
            db.execute("INSERT INTO candidates (vacancy_id, first_name, surname, email, phone, source, referred_by, "
                       "notes, cv_name, cv_stored, created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (v["id"], first.title(), surname.title(), (request.form.get("email") or "").strip() or None,
                        (request.form.get("phone") or "").strip() or None, "Referral", me["emp_no"],
                        (request.form.get("note") or "").strip() or None, cv_name, cv_stored, _who()))
            audit("Refer candidate", f"{first} {surname} for {v['title']}", emp_no=me["emp_no"])
            flash(f"Thank you. {first.title()} is referred for {v['title']}.", "ok")
        db.commit()
        return redirect(url_for("recruitment.jobs"))
    rows = all_("SELECT v.*, d.description dept FROM vacancies v LEFT JOIN departments d ON d.code = v.department "
                "WHERE v.status = 'OPEN' AND v.internal = 1 AND (v.closing_date IS NULL OR v.closing_date >= ?) "
                "ORDER BY v.closing_date IS NULL, v.closing_date, v.id DESC", (date.today().isoformat(),))
    mine = []
    if me:
        mine = all_("SELECT c.*, v.title FROM candidates c JOIN vacancies v ON v.id = c.vacancy_id "
                    "WHERE c.emp_no = ? OR c.referred_by = ? ORDER BY c.id DESC", (me["emp_no"], me["emp_no"]))
    return render_template("recruitment/jobs.html", rows=rows, mine=mine, me=me)


# ------------------------------------------------------------------ managers: ask for a post
@bp.route("/request", methods=["GET", "POST"])
@login_required
def ask():
    me = g.get("me")
    if not (me and g.get("my_team_count")) and not _admin():
        abort(403)
    db = get_db()
    if request.method == "POST":
        vals, problems = _vacancy_form()
        if not vals["justification"]:
            problems.append("Say why the post is needed.")
        if problems:
            for p in problems:
                flash(p, "error")
            return render_template("recruitment/ask.html", v=request.form, o=_options(), mine=[], me=me)
        if me and not vals["hiring_manager"]:
            vals["hiring_manager"] = me["emp_no"]
        vals.update(status="PENDING", requested_by=_who())
        cols = list(vals)
        db.execute(f"INSERT INTO vacancies ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(vals.values()))
        audit("Ask for a post", vals["title"], emp_no=me["emp_no"] if me else None)
        db.commit()
        flash("Your request is sent to HR.", "ok")
        return redirect(url_for("recruitment.ask"))
    mine = all_("SELECT v.*, (SELECT COUNT(*) FROM candidates c WHERE c.vacancy_id = v.id AND c.stage NOT IN "
                "('REJECTED','WITHDRAWN')) active FROM vacancies v WHERE v.hiring_manager = ? ORDER BY v.id DESC",
                (me["emp_no"] if me else "",))
    return render_template("recruitment/ask.html", v={"internal": 1, "openings": 1, "category": "Permanent"},
                           o=_options(), mine=mine, me=me)


# ------------------------------------------------------------------ HR: vacancies
@bp.route("/", methods=["GET", "POST"])
@login_required
def index():
    if not _admin():
        if g.get("me") and g.get("my_team_count"):
            return redirect(url_for("recruitment.ask"))
        return redirect(url_for("recruitment.jobs"))
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "new":
            vals, problems = _vacancy_form()
            if problems:
                for p in problems:
                    flash(p, "error")
                return redirect(url_for("recruitment.index"))
            vals.update(status="OPEN", requested_by=_who(), hr_by=_who(), hr_at=_now())
            cols = list(vals)
            cur = db.execute(f"INSERT INTO vacancies ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                             list(vals.values()))
            audit("Open vacancy", vals["title"])
            db.commit()
            flash("Vacancy opened.", "ok")
            return redirect(url_for("recruitment.vacancy", vid=cur.lastrowid))
        v = _vacancy(request.form.get("id", type=int))
        note = (request.form.get("note") or "").strip() or None
        if action in ("approve", "decline") and v["status"] == "PENDING":
            if action == "decline" and not note:
                flash("Say why the request is declined.", "error")
            else:
                db.execute("UPDATE vacancies SET status = ?, hr_by = ?, hr_at = ?, hr_note = ? WHERE id = ?",
                           ("OPEN" if action == "approve" else "DECLINED", _who(), _now(), note, v["id"]))
                audit("Approve post" if action == "approve" else "Decline post", v["title"])
                flash(f"{v['title']}: {'opened' if action == 'approve' else 'declined'}.", "ok")
        db.commit()
        return redirect(url_for("recruitment.index", status=request.args.get("status", "")))
    status = request.args.get("status", "active")
    sql = ("SELECT v.*, d.description dept, " + NAME + " manager_name, "
           "(SELECT COUNT(*) FROM candidates c WHERE c.vacancy_id = v.id) total, "
           "(SELECT COUNT(*) FROM candidates c WHERE c.vacancy_id = v.id AND c.stage NOT IN ('REJECTED','WITHDRAWN','HIRED')) active, "
           "(SELECT COUNT(*) FROM candidates c WHERE c.vacancy_id = v.id AND c.stage = 'HIRED') hired "
           "FROM vacancies v LEFT JOIN departments d ON d.code = v.department "
           "LEFT JOIN employees e ON e.emp_no = v.hiring_manager")
    args: list = []
    if status == "active":
        sql += " WHERE v.status IN ('OPEN','ON_HOLD')"
    elif status:
        sql += " WHERE v.status = ?"
        args.append(status)
    rows = all_(sql + " ORDER BY v.id DESC", args)
    pending = all_(f"SELECT v.*, d.description dept, {NAME} manager_name FROM vacancies v "
                   f"LEFT JOIN departments d ON d.code = v.department LEFT JOIN employees e ON e.emp_no = v.hiring_manager "
                   f"WHERE v.status = 'PENDING' ORDER BY v.id")
    stats = one("SELECT (SELECT COUNT(*) FROM vacancies WHERE status = 'OPEN') open, "
                "(SELECT COUNT(*) FROM candidates c JOIN vacancies v ON v.id = c.vacancy_id WHERE v.status IN ('OPEN','ON_HOLD') "
                " AND c.stage NOT IN ('REJECTED','WITHDRAWN','HIRED')) active, "
                "(SELECT COUNT(*) FROM interviews WHERE status = 'SCHEDULED' AND at >= ?) upcoming, "
                "(SELECT COUNT(*) FROM candidates WHERE stage = 'HIRED' AND moved_at >= ?) hired",
                (date.today().isoformat(), (date.today() - timedelta(days=90)).isoformat()))
    return render_template("recruitment/index.html", rows=rows, pending=pending, status=status, stats=stats,
                           o=_options(), statuses=VACANCY_STATUS)


@bp.route("/vacancy/<int:vid>", methods=["GET", "POST"])
@login_required
def vacancy(vid):
    v = _vacancy(vid)
    if not _can_see(v):
        abort(403)
    db = get_db()
    if request.method == "POST":
        if not _admin():
            abort(403)
        action = request.form.get("action")
        if action == "edit":
            vals, problems = _vacancy_form()
            if problems:
                for p in problems:
                    flash(p, "error")
            else:
                db.execute(f"UPDATE vacancies SET {', '.join(f'{k} = ?' for k in vals)} WHERE id = ?",
                           [*vals.values(), vid])
                audit("Edit vacancy", vals["title"])
                flash("Saved.", "ok")
        elif action in ("OPEN", "ON_HOLD", "CLOSED", "FILLED"):
            db.execute("UPDATE vacancies SET status = ? WHERE id = ?", (action, vid))
            audit("Vacancy " + VACANCY_STATUS[action].lower(), v["title"])
            flash(f"The vacancy is {VACANCY_STATUS[action].lower()}.", "ok")
        elif action == "delete" and not one("SELECT 1 FROM candidates WHERE vacancy_id = ?", (vid,)):
            db.execute("DELETE FROM vacancies WHERE id = ?", (vid,))
            audit("Delete vacancy", v["title"])
            db.commit()
            flash("Vacancy deleted.", "ok")
            return redirect(url_for("recruitment.index"))
        elif action == "add":
            first, surname = (request.form.get("first_name") or "").strip(), (request.form.get("surname") or "").strip()
            if not first or not surname:
                flash("Enter the candidate's first name and surname.", "error")
            else:
                cv = _save_cv(request.files.get("cv"))
                if cv is not False:
                    cv_name, cv_stored = cv or (None, None)
                    f = request.form
                    source = f.get("source") if f.get("source") in SOURCES else "Advert"
                    db.execute("INSERT INTO candidates (vacancy_id, first_name, surname, email, phone, id_no, sex, source, "
                               "referred_by, current_employer, expected_salary, notice, notes, cv_name, cv_stored, "
                               "created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                               (vid, first.title(), surname.title(), (f.get("email") or "").strip() or None,
                                (f.get("phone") or "").strip() or None, (f.get("id_no") or "").strip() or None,
                                f.get("sex") or None, source, (f.get("referred_by") or "").strip() or None,
                                (f.get("current_employer") or "").strip() or None,
                                f.get("expected_salary", type=float), (f.get("notice") or "").strip() or None,
                                (f.get("notes") or "").strip() or None, cv_name, cv_stored, _who()))
                    audit("Add candidate", f"{first} {surname} for {v['title']}")
                    flash(f"{first.title()} {surname.title()} added.", "ok")
        db.commit()
        return redirect(url_for("recruitment.vacancy", vid=vid))
    cands = all_("SELECT c.*, (SELECT ROUND(AVG(score), 1) FROM interviews i WHERE i.candidate_id = c.id "
                 "AND i.score IS NOT NULL) score, (SELECT MIN(at) FROM interviews i WHERE i.candidate_id = c.id "
                 "AND i.status = 'SCHEDULED') next_at FROM candidates c WHERE c.vacancy_id = ? ORDER BY c.id", (vid,))
    if not _admin():  # the hiring manager sees the people HR has shortlisted
        cands = [c for c in cands if c["stage"] in ("SHORTLISTED", "INTERVIEW", "OFFER", "HIRED")]
    columns = [(s, [c for c in cands if c["stage"] == s]) for s in PIPELINE]
    out = [c for c in cands if c["stage"] in ("REJECTED", "WITHDRAWN")]
    return render_template("recruitment/vacancy.html", v=v, columns=columns, out=out, o=_options(),
                           admin=_admin(), sources=SOURCES, total=len(cands))


@bp.route("/cv/<int:cid>")
@login_required
def cv(cid):
    c = _candidate(cid)
    if not c["cv_stored"] or not _can_see(_vacancy(c["vacancy_id"])):
        abort(404)
    path = _folder() / c["cv_stored"]
    if not path.is_file():
        abort(404)
    return send_file(path, download_name=c["cv_name"] or path.name)


# ------------------------------------------------------------------ candidate: stages, interviews, offer, hire
def _hire(c, v, emp_no: str) -> str | None:
    """Make the staff record from the candidate and the vacancy. Returns an error, or None."""
    db = get_db()
    emp_no = emp_no.strip().upper()
    if not emp_no:
        return "Enter the new staff number."
    if one("SELECT 1 FROM employees WHERE emp_no = ?", (emp_no,)):
        return f"Staff number {emp_no} is already in use."
    start = c["offer_start"] or date.today().isoformat()
    cols = {"emp_no": emp_no, "first_name": c["first_name"].upper(), "surname": c["surname"].upper(),
            "sex": c["sex"], "id_no": c["id_no"], "mobile": c["phone"], "email": c["email"],
            "department": v["department"], "section": v["section"], "position": v["position"], "grade": v["grade"],
            "category": v["category"] or "Permanent", "employment_date": start, "designation": v["title"],
            "manager_no": v["hiring_manager"], "location": v["location"]}
    have = {r[1] for r in db.execute("PRAGMA table_info(employees)")}
    cols = {k: val for k, val in cols.items() if k in have}
    db.execute(f"INSERT INTO employees ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values()))
    if c["cv_stored"] and (_folder() / c["cv_stored"]).is_file():  # the CV goes on the new staff file
        from .hr import _folder as doc_folder
        stored = f"{emp_no}_{uuid4().hex[:12]}{Path(c['cv_stored']).suffix}"
        shutil.copyfile(_folder() / c["cv_stored"], doc_folder() / stored)
        db.execute("INSERT INTO staff_documents (emp_no, doc_type, title, file_name, stored, size_bytes, status, "
                   "hr_only, uploaded_by, verified_by, verified_at) VALUES (?,?,?,?,?,?,'VERIFIED',0,?,?,?)",
                   (emp_no, "CV", "CV from recruitment", c["cv_name"], stored, (doc_folder() / stored).stat().st_size,
                    _who(), _who(), _now()))
    d0 = date.fromisoformat(start)
    db.executemany("INSERT INTO onboarding_tasks (emp_no, task, owner, due_on, sort) VALUES (?,?,?,?,?)",
                   [(emp_no, t, o, (d0 + timedelta(days=n)).isoformat(), i) for i, (t, o, n) in enumerate(ONBOARDING)])
    db.execute("UPDATE candidates SET stage = 'HIRED', emp_no = ?, moved_at = ?, offer_status = 'ACCEPTED' WHERE id = ?",
               (emp_no, _now(), c["id"]))
    hired = one("SELECT COUNT(*) n FROM candidates WHERE vacancy_id = ? AND stage = 'HIRED'", (v["id"],))["n"]
    if hired >= v["openings"]:
        db.execute("UPDATE vacancies SET status = 'FILLED' WHERE id = ?", (v["id"],))
    audit("Hire", f"{c['first_name']} {c['surname']} as {v['title']} from {start}", emp_no=emp_no)
    return None


@bp.route("/candidate/<int:cid>", methods=["GET", "POST"])
@login_required
def candidate(cid):
    c = _candidate(cid)
    v = _vacancy(c["vacancy_id"])
    if not _can_see(v) or (not _admin() and c["stage"] not in ("SHORTLISTED", "INTERVIEW", "OFFER", "HIRED")):
        abort(403)
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        f = request.form
        if action == "feedback":       # the hiring manager or HR scores an interview
            i = one("SELECT * FROM interviews WHERE id = ? AND candidate_id = ?", (f.get("iid", type=int), cid))
            score = f.get("score", type=float)
            if not i or i["status"] == "CANCELLED":
                abort(400)
            if score is None or not 1 <= score <= 5 or f.get("recommendation") not in RECOMMEND:
                flash("Give a score from 1 to 5 and a recommendation.", "error")
            else:
                db.execute("UPDATE interviews SET status = 'DONE', score = ?, recommendation = ?, feedback = ?, "
                           "feedback_by = ?, feedback_at = ? WHERE id = ?",
                           (score, f.get("recommendation"), (f.get("feedback") or "").strip() or None, _who(), _now(),
                            i["id"]))
                audit("Interview feedback", f"{c['first_name']} {c['surname']}: {score:g}, {f.get('recommendation')}")
                flash("Feedback saved.", "ok")
            db.commit()
            return redirect(url_for("recruitment.candidate", cid=cid))
        if not _admin():
            abort(403)
        if action == "move" and f.get("stage") in STAGES and f.get("stage") not in ("HIRED", "OFFER"):
            if f.get("stage") == "REJECTED" and not (f.get("note") or "").strip():
                flash("Say why the candidate is not taken.", "error")
            else:
                db.execute("UPDATE candidates SET stage = ?, moved_at = ?, reject_reason = CASE WHEN ? = 'REJECTED' "
                           "THEN ? ELSE reject_reason END WHERE id = ?",
                           (f["stage"], _now(), f["stage"], (f.get("note") or "").strip() or None, cid))
                audit("Move candidate", f"{c['first_name']} {c['surname']} to {STAGES[f['stage']]}")
        elif action == "notes":
            fields = ["email", "phone", "id_no", "sex", "current_employer", "notice", "notes"]
            db.execute(f"UPDATE candidates SET {', '.join(f'{k} = ?' for k in fields)}, expected_salary = ? WHERE id = ?",
                       [*((f.get(k) or "").strip() or None for k in fields), f.get("expected_salary", type=float), cid])
            cvf = _save_cv(request.files.get("cv"))
            if cvf:
                db.execute("UPDATE candidates SET cv_name = ?, cv_stored = ? WHERE id = ?", (*cvf, cid))
            flash("Saved.", "ok")
        elif action == "schedule":
            when = f.get("at")
            if not when:
                flash("Choose the date and time.", "error")
            else:
                db.execute("INSERT INTO interviews (candidate_id, at, mode, place, panel, created_by) VALUES (?,?,?,?,?,?)",
                           (cid, when.replace("T", " "), f.get("mode") if f.get("mode") in MODES else "In person",
                            (f.get("place") or "").strip() or None, (f.get("panel") or "").strip() or None, _who()))
                if c["stage"] in ("APPLIED", "SCREENING", "SHORTLISTED"):
                    db.execute("UPDATE candidates SET stage = 'INTERVIEW', moved_at = ? WHERE id = ?", (_now(), cid))
                audit("Schedule interview", f"{c['first_name']} {c['surname']} on {when}")
                flash("Interview scheduled.", "ok")
        elif action == "cancel_interview":
            db.execute("UPDATE interviews SET status = 'CANCELLED' WHERE id = ? AND candidate_id = ?",
                       (f.get("iid", type=int), cid))
        elif action == "offer":
            salary, start = f.get("offer_salary", type=float), f.get("offer_start")
            if not salary or not start:
                flash("Enter the salary offered and the start date.", "error")
            else:
                db.execute("UPDATE candidates SET stage = 'OFFER', offer_salary = ?, offer_start = ?, "
                           "offer_status = 'MADE', offer_at = ?, moved_at = ? WHERE id = ?",
                           (salary, start, _now(), _now(), cid))
                audit("Make offer", f"{c['first_name']} {c['surname']}: {salary:,.2f} from {start}")
                flash("Offer recorded. Print the offer letter from this page.", "ok")
        elif action == "offer_declined" and c["stage"] == "OFFER":
            db.execute("UPDATE candidates SET offer_status = 'DECLINED', stage = 'WITHDRAWN', moved_at = ?, "
                       "reject_reason = 'Declined the offer' WHERE id = ?", (_now(), cid))
            audit("Offer declined", f"{c['first_name']} {c['surname']}")
        elif action == "hire" and c["stage"] == "OFFER":
            if c["emp_no"] and one("SELECT 1 FROM employees WHERE emp_no = ?", (c["emp_no"],)):
                # an internal move: the staff member takes the new job
                db.execute("UPDATE employees SET designation = ?, department = COALESCE(?, department), "
                           "position = COALESCE(?, position), grade = COALESCE(?, grade), "
                           "manager_no = COALESCE(?, manager_no) WHERE emp_no = ?",
                           (v["title"], v["department"], v["position"], v["grade"], v["hiring_manager"], c["emp_no"]))
                db.execute("UPDATE candidates SET stage = 'HIRED', moved_at = ?, offer_status = 'ACCEPTED' WHERE id = ?",
                           (_now(), cid))
                if one("SELECT COUNT(*) n FROM candidates WHERE vacancy_id = ? AND stage = 'HIRED'", (v["id"],))["n"] >= v["openings"]:
                    db.execute("UPDATE vacancies SET status = 'FILLED' WHERE id = ?", (v["id"],))
                audit("Internal move", f"to {v['title']}", emp_no=c["emp_no"])
                db.commit()
                flash("Moved into the new job. Update the pay entries for the new salary.", "ok")
                return redirect(url_for("personnel.edit", emp_no=c["emp_no"]))
            err = _hire(c, v, f.get("emp_no") or "")
            if err:
                flash(err, "error")
            else:
                db.commit()
                flash("Hired. Finish the staff record and set up pay; the onboarding checklist is ready.", "ok")
                return redirect(url_for("personnel.edit", emp_no=f.get("emp_no").strip().upper()))
        db.commit()
        return redirect(url_for("recruitment.candidate", cid=cid))
    interviews = all_("SELECT * FROM interviews WHERE candidate_id = ? ORDER BY at", (cid,))
    referrer = one(f"SELECT {NAME} name FROM employees e WHERE e.emp_no = ?", (c["referred_by"],)) if c["referred_by"] else None
    return render_template("recruitment/candidate.html", c=c, v=v, interviews=interviews, admin=_admin(),
                           stages=STAGES, modes=MODES, recommend=RECOMMEND, referrer=referrer,
                           now=datetime.now().strftime("%Y-%m-%dT%H:%M"), today=date.today().isoformat(),
                           next_no=_next_emp_no())


def _next_emp_no() -> str:
    """A suggestion for the new staff number: one more than the highest numeric one."""
    nums = [r["emp_no"] for r in all_("SELECT emp_no FROM employees")]
    best = max((n for n in nums if n.isdigit()), key=lambda n: (len(n), n), default=None)
    if best:
        return str(int(best) + 1).zfill(len(best))
    return ""


@bp.route("/candidate/<int:cid>/offer-letter")
@requires("recruitment_admin")
def offer_letter(cid):
    c = _candidate(cid)
    if not c["offer_salary"]:
        abort(404)
    return render_template("recruitment/offer_letter.html", c=c, v=_vacancy(c["vacancy_id"]),
                           company=one("SELECT * FROM company WHERE id = 1"), today=date.today())


# ------------------------------------------------------------------ onboarding
@bp.route("/onboarding", methods=["GET", "POST"])
@requires("recruitment_admin")
def onboarding():
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "toggle":
            t = one("SELECT * FROM onboarding_tasks WHERE id = ?", (request.form.get("id", type=int),))
            if t:
                if t["done_at"]:
                    db.execute("UPDATE onboarding_tasks SET done_at = NULL, done_by = NULL WHERE id = ?", (t["id"],))
                else:
                    db.execute("UPDATE onboarding_tasks SET done_at = ?, done_by = ? WHERE id = ?", (_now(), _who(), t["id"]))
        elif action == "add":
            emp = request.form.get("emp_no")
            task = (request.form.get("task") or "").strip()
            if emp and task and one("SELECT 1 FROM employees WHERE emp_no = ?", (emp,)):
                db.execute("INSERT INTO onboarding_tasks (emp_no, task, owner, due_on, sort) VALUES (?,?,?,?,99)",
                           (emp, task, (request.form.get("owner") or "HR").strip(), request.form.get("due_on") or None))
        elif action == "start":    # a checklist for someone added without recruitment
            emp = one("SELECT * FROM employees WHERE emp_no = ?", (request.form.get("emp_no"),))
            if emp and not one("SELECT 1 FROM onboarding_tasks WHERE emp_no = ?", (emp["emp_no"],)):
                d0 = date.fromisoformat(emp["employment_date"]) if emp["employment_date"] else date.today()
                db.executemany("INSERT INTO onboarding_tasks (emp_no, task, owner, due_on, sort) VALUES (?,?,?,?,?)",
                               [(emp["emp_no"], t, o, (d0 + timedelta(days=n)).isoformat(), i)
                                for i, (t, o, n) in enumerate(ONBOARDING)])
        db.commit()
        return redirect(url_for("recruitment.onboarding", show=request.args.get("show", "")))
    show_all = request.args.get("show") == "all"
    people = all_(f"SELECT e.emp_no, {NAME} name, e.designation, e.employment_date, COUNT(t.id) tasks, "
                  f"SUM(t.done_at IS NOT NULL) done FROM onboarding_tasks t JOIN employees e ON e.emp_no = t.emp_no "
                  f"GROUP BY e.emp_no " + ("" if show_all else "HAVING done < tasks ") +
                  "ORDER BY e.employment_date DESC")
    tasks = {}
    for t in all_("SELECT * FROM onboarding_tasks ORDER BY sort, id"):
        tasks.setdefault(t["emp_no"], []).append(t)
    recent = all_(f"SELECT e.emp_no, {NAME} name FROM employees e WHERE e.terminated = 0 AND e.employment_date >= ? "
                  f"AND e.emp_no NOT IN (SELECT emp_no FROM onboarding_tasks) ORDER BY e.employment_date DESC",
                  ((date.today() - timedelta(days=120)).isoformat(),))
    return render_template("recruitment/onboarding.html", people=people, tasks=tasks, show_all=show_all,
                           recent=recent, today=date.today().isoformat())
