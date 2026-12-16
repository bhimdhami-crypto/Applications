"""Staff documents, profile change requests, the staff file and the approvals inbox."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request, send_file,
                   session, url_for)
from werkzeug.utils import secure_filename

from .auth import login_required, requires
from .db import all_, audit, current_company, get_db, one

bp = Blueprint("hr", __name__, url_prefix="/hr")

NAME = "TRIM(e.first_name || ' ' || COALESCE(e.middle_name || ' ', '') || e.surname)"
DOC_TYPES = ["National ID", "Passport", "KRA PIN certificate", "NSSF card", "SHA card", "Academic certificate",
             "Professional certificate", "Employment contract", "Offer letter", "Appointment letter",
             "Confirmation letter", "CV", "Certificate of good conduct", "Medical report", "Bank details",
             "Work permit", "Disciplinary letter", "Exit and clearance", "Other"]
STAFF_DOC_TYPES = [t for t in DOC_TYPES if t not in ("Disciplinary letter", "Exit and clearance")]
FILE_TYPES = {".pdf", ".jpg", ".jpeg", ".png", ".doc", ".docx", ".xls", ".xlsx"}
MAX_BYTES = 10 * 1024 * 1024
# Details only HR changes; staff ask for a change and HR approves it.
CHANGE_FIELDS = {"first_name": "First name", "middle_name": "Middle name", "surname": "Surname",
                 "marital_status": "Marital status", "spouse": "Spouse", "date_of_birth": "Date of birth",
                 "id_no": "ID number", "passport_no": "Passport number", "pin_no": "KRA PIN",
                 "nssf_no": "NSSF number", "nhif_no": "SHA number", "bank_ref": "Bank and branch",
                 "bank_account": "Bank account number"}


def _admin() -> bool:
    return "documents_admin" in g.perms


def _who() -> str:
    me = g.get("me")
    return f"{me['first_name']} {me['surname']}".title() if me else (session.get("user_name") or "")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _folder() -> Path:
    p = Path(current_app.config["UPLOAD_DIR"]) / "documents" / current_company()["code"]
    p.mkdir(parents=True, exist_ok=True)
    return p


def save_document(emp_no: str, f, doc_type: str, *, title=None, issued=None, expires=None, hr_only=False,
                  status="PENDING") -> int | None:
    """Store an uploaded file for a staff member; flashes and returns None when it is refused."""
    if not f or not f.filename:
        flash("Choose the file to upload.", "error")
        return None
    ext = Path(f.filename).suffix.lower()
    if ext not in FILE_TYPES:
        flash("Upload a PDF, picture, Word or Excel file.", "error")
        return None
    f.stream.seek(0, 2)
    size = f.stream.tell()
    f.stream.seek(0)
    if size > MAX_BYTES:
        flash("The file is larger than 10 MB.", "error")
        return None
    stored = f"{emp_no}_{uuid4().hex[:12]}{ext}"
    f.save(_folder() / stored)
    cur = get_db().execute(
        "INSERT INTO staff_documents (emp_no, doc_type, title, file_name, stored, size_bytes, issued_on, expires_on, "
        "status, hr_only, uploaded_by, verified_by, verified_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (emp_no, doc_type if doc_type in DOC_TYPES else "Other", title or None,
         secure_filename(f.filename) or f"document{ext}", stored, size, issued or None, expires or None, status,
         1 if hr_only else 0, _who(), _who() if status == "VERIFIED" else None, _now() if status == "VERIFIED" else None))
    audit("Upload document", doc_type, emp_no=emp_no)
    return cur.lastrowid


def _employee(emp_no):
    e = one(f"SELECT e.*, {NAME} name, d.description dept, m.first_name || ' ' || m.surname manager_name "
            f"FROM employees e LEFT JOIN departments d ON d.code = e.department "
            f"LEFT JOIN employees m ON m.emp_no = e.manager_no WHERE e.emp_no = ?", (emp_no,))
    if not e:
        abort(404)
    return e


def _display(field, value):
    if field == "bank_ref" and value:
        b = one("SELECT name, branch FROM bank_codes WHERE bank_ref = ?", (value,))
        return f"{value} - {b['name']}, {b['branch'] or ''}" if b else value
    return value or ""


# ------------------------------------------------------------------ files
@bp.route("/documents/<int:doc_id>/file")
@login_required
def document_file(doc_id):
    d = one("SELECT * FROM staff_documents WHERE id = ?", (doc_id,))
    me = g.get("me")
    if not d or not (_admin() or (me and me["emp_no"] == d["emp_no"] and not d["hr_only"])):
        abort(404)
    path = _folder() / d["stored"]
    if not path.is_file():
        abort(404)
    return send_file(path, download_name=d["file_name"])


# ------------------------------------------------------------------ staff: my documents and change requests
@bp.route("/me/documents", methods=["GET", "POST"])
@login_required
def my_documents():
    me = g.get("me")
    if not me:
        abort(403, "This login is not linked to a staff record in this company.")
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "upload":
            doc_type = request.form.get("doc_type", "Other")
            if save_document(me["emp_no"], request.files.get("file"),
                             doc_type if doc_type in STAFF_DOC_TYPES else "Other",
                             title=(request.form.get("title") or "").strip(), issued=request.form.get("issued_on"),
                             expires=request.form.get("expires_on")):
                flash("Uploaded. HR will check it.", "ok")
        elif action == "delete":
            d = one("SELECT * FROM staff_documents WHERE id = ? AND emp_no = ? AND status = 'PENDING' AND hr_only = 0",
                    (request.form.get("id", type=int), me["emp_no"]))
            if d:
                (_folder() / d["stored"]).unlink(missing_ok=True)
                db.execute("DELETE FROM staff_documents WHERE id = ?", (d["id"],))
                audit("Remove own document", d["doc_type"], emp_no=me["emp_no"])
        elif action == "change":
            field = request.form.get("field")
            new = (request.form.get("new_value") or "").strip()
            if field not in CHANGE_FIELDS or not new:
                flash("Choose what to change and enter the new value.", "error")
            elif one("SELECT 1 FROM profile_changes WHERE emp_no = ? AND field = ? AND status = 'PENDING'",
                     (me["emp_no"], field)):
                flash(f"You already have a request for {CHANGE_FIELDS[field].lower()} waiting for HR.", "error")
            else:
                doc_id = None
                f = request.files.get("file")
                if f and f.filename:
                    doc_id = save_document(me["emp_no"], f, request.form.get("doc_type") or "Other",
                                           title=f"For change of {CHANGE_FIELDS[field].lower()}")
                db.execute("INSERT INTO profile_changes (emp_no, field, old_value, new_value, reason, document_id) "
                           "VALUES (?,?,?,?,?,?)", (me["emp_no"], field, me[field], new,
                                                    (request.form.get("reason") or "").strip() or None, doc_id))
                audit("Ask to change details", CHANGE_FIELDS[field], emp_no=me["emp_no"])
                flash("Your request is sent to HR.", "ok")
        elif action == "cancel_change":
            db.execute("UPDATE profile_changes SET status = 'CANCELLED' WHERE id = ? AND emp_no = ? AND status = 'PENDING'",
                       (request.form.get("id", type=int), me["emp_no"]))
        db.commit()
        return redirect(url_for("hr.my_documents"))
    docs = all_("SELECT * FROM staff_documents WHERE emp_no = ? AND hr_only = 0 ORDER BY created_at DESC", (me["emp_no"],))
    changes = all_("SELECT * FROM profile_changes WHERE emp_no = ? ORDER BY id DESC LIMIT 30", (me["emp_no"],))
    banks = [(r[0], f"{r[1]}, {r[2] or ''}") for r in all_("SELECT bank_ref, name, branch FROM bank_codes ORDER BY name, branch")]
    return render_template("hr/my_documents.html", docs=docs, changes=changes, doc_types=STAFF_DOC_TYPES,
                           fields=CHANGE_FIELDS, banks=banks, me=me, display=_display,
                           today=date.today().isoformat())


# ------------------------------------------------------------------ HR: documents
@bp.route("/documents", methods=["GET", "POST"])
@requires("documents_admin")
def documents():
    db = get_db()
    if request.method == "POST":
        d = one("SELECT * FROM staff_documents WHERE id = ?", (request.form.get("id", type=int),))
        if d:
            action = request.form.get("action")
            if action in ("verify", "reject"):
                db.execute("UPDATE staff_documents SET status = ?, verified_by = ?, verified_at = ?, note = ? WHERE id = ?",
                           ("VERIFIED" if action == "verify" else "REJECTED", _who(), _now(),
                            (request.form.get("note") or "").strip() or d["note"], d["id"]))
                audit("Verify document" if action == "verify" else "Reject document", d["doc_type"], emp_no=d["emp_no"])
            db.commit()
        return redirect(request.referrer or url_for("hr.documents"))
    view = request.args.get("view", "pending")
    today = date.today().isoformat()
    soon = (date.today() + timedelta(days=60)).isoformat()
    base = (f"SELECT d.*, {NAME} name FROM staff_documents d JOIN employees e ON e.emp_no = d.emp_no ")
    if view == "expiring":
        rows = all_(base + "WHERE d.expires_on IS NOT NULL AND d.expires_on <= ? AND e.terminated = 0 "
                           "AND d.status <> 'REJECTED' ORDER BY d.expires_on", (soon,))
    elif view == "all":
        q = (request.args.get("q") or "").strip()
        rows = all_(base + f"WHERE (? = '' OR d.emp_no LIKE ? OR {NAME} LIKE ? OR d.doc_type LIKE ?) "
                           f"ORDER BY d.created_at DESC LIMIT 300", (q, f"%{q}%", f"%{q}%", f"%{q}%"))
    else:
        rows = all_(base + "WHERE d.status = 'PENDING' ORDER BY d.created_at")
    counts = {"pending": one("SELECT COUNT(*) n FROM staff_documents WHERE status = 'PENDING'")["n"],
              "expiring": one("SELECT COUNT(*) n FROM staff_documents d JOIN employees e ON e.emp_no = d.emp_no "
                              "WHERE d.expires_on IS NOT NULL AND d.expires_on <= ? AND e.terminated = 0 "
                              "AND d.status <> 'REJECTED'", (soon,))["n"]}
    return render_template("hr/documents.html", rows=rows, view=view, counts=counts, today=today,
                           q=request.args.get("q", ""))


# ------------------------------------------------------------------ HR: change requests
@bp.route("/changes", methods=["GET", "POST"])
@requires("documents_admin")
def changes():
    db = get_db()
    if request.method == "POST":
        c = one("SELECT * FROM profile_changes WHERE id = ? AND status = 'PENDING'", (request.form.get("id", type=int),))
        if c and c["field"] in CHANGE_FIELDS:
            approve = request.form.get("action") == "approve"
            note = (request.form.get("note") or "").strip() or None
            if not approve and not note:
                flash("Say why the change is declined.", "error")
                return redirect(url_for("hr.changes"))
            if c["document_id"]:     # the supporting document is checked with the request
                db.execute("UPDATE staff_documents SET status = ?, verified_by = ?, verified_at = ? WHERE id = ? "
                           "AND status = 'PENDING'", ("VERIFIED" if approve else "REJECTED", _who(), _now(), c["document_id"]))
            if approve:
                db.execute(f"UPDATE employees SET {c['field']} = ? WHERE emp_no = ?", (c["new_value"], c["emp_no"]))
            db.execute("UPDATE profile_changes SET status = ?, decided_by = ?, decided_at = ?, note = ? WHERE id = ?",
                       ("APPROVED" if approve else "DECLINED", _who(), _now(), note, c["id"]))
            audit("Approve details change" if approve else "Decline details change",
                  f"{CHANGE_FIELDS[c['field']]}: {c['old_value'] or ''} -> {c['new_value']}", emp_no=c["emp_no"])
            db.commit()
            flash("Approved and saved to the staff record." if approve else "Declined.", "ok")
        return redirect(url_for("hr.changes"))
    pending = all_(f"SELECT c.*, {NAME} name, d.file_name doc_name FROM profile_changes c "
                   f"JOIN employees e ON e.emp_no = c.emp_no LEFT JOIN staff_documents d ON d.id = c.document_id "
                   f"WHERE c.status = 'PENDING' ORDER BY c.id")
    done = all_(f"SELECT c.*, {NAME} name FROM profile_changes c JOIN employees e ON e.emp_no = c.emp_no "
                f"WHERE c.status <> 'PENDING' ORDER BY c.id DESC LIMIT 50")
    return render_template("hr/changes.html", pending=pending, done=done, fields=CHANGE_FIELDS, display=_display)


# ------------------------------------------------------------------ HR: the staff file
@bp.route("/staff/<emp_no>", methods=["GET", "POST"])
@requires("documents_admin")
def staff_file(emp_no):
    e = _employee(emp_no)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "upload":
            if save_document(emp_no, request.files.get("file"), request.form.get("doc_type", "Other"),
                             title=(request.form.get("title") or "").strip(), issued=request.form.get("issued_on"),
                             expires=request.form.get("expires_on"), hr_only=bool(request.form.get("hr_only")),
                             status="VERIFIED"):
                flash("Uploaded.", "ok")
        elif action == "delete_doc":
            d = one("SELECT * FROM staff_documents WHERE id = ? AND emp_no = ?", (request.form.get("id", type=int), emp_no))
            if d:
                (_folder() / d["stored"]).unlink(missing_ok=True)
                get_db().execute("DELETE FROM staff_documents WHERE id = ?", (d["id"],))
                audit("Delete document", f"{d['doc_type']} {d['file_name']}", emp_no=emp_no)
        get_db().commit()
        return redirect(url_for("hr.staff_file", emp_no=emp_no))
    docs = all_("SELECT * FROM staff_documents WHERE emp_no = ? ORDER BY doc_type, created_at DESC", (emp_no,))
    kin = all_("SELECT * FROM next_of_kin WHERE emp_no = ? ORDER BY id", (emp_no,))
    team = all_(f"SELECT e.emp_no, {NAME} name, e.designation FROM employees e WHERE e.manager_no = ? AND e.terminated = 0 "
                f"ORDER BY e.first_name", (emp_no,))
    leave = all_("SELECT r.*, k.name kind_name FROM leave_requests r JOIN leave_kinds k ON k.code = r.kind "
                 "WHERE r.emp_no = ? ORDER BY r.start_date DESC LIMIT 8", (emp_no,))
    reviews = all_("SELECT r.*, c.name cycle_name FROM reviews r JOIN review_cycles c ON c.id = r.cycle_id "
                   "WHERE r.emp_no = ? ORDER BY c.period_end DESC", (emp_no,))
    changes_ = all_("SELECT * FROM profile_changes WHERE emp_no = ? ORDER BY id DESC LIMIT 10", (emp_no,))
    login = one("SELECT code, active, category FROM users WHERE emp_no = ? AND company = ?",
                (emp_no, current_company()["code"]))
    history = all_("SELECT at, user, action, detail FROM audit_log WHERE emp_no = ? ORDER BY id DESC LIMIT 15", (emp_no,))
    from .leave_rules import balances
    bal = [b for b in balances(get_db(), e, date.today().year) if b["kind"]["annual"] or b["kind"]["code"] == "SICK"]
    return render_template("hr/staff_file.html", e=e, docs=docs, kin=kin, team=team, leave=leave, reviews=reviews,
                           changes=changes_, login=login, history=history, bal=bal, doc_types=DOC_TYPES,
                           fields=CHANGE_FIELDS, today=date.today().isoformat())


# ------------------------------------------------------------------ the approvals inbox
def inbox_items() -> list[dict]:
    """Everything waiting for the signed-in user to decide, newest last."""
    me = g.get("me")
    perms = g.perms
    items: list[dict] = []
    leave_sql = (f"SELECT r.id, r.start_date, r.end_date, r.days, r.status, r.created_at, k.name kind_name, {NAME} name "
                 f"FROM leave_requests r JOIN leave_kinds k ON k.code = r.kind JOIN employees e ON e.emp_no = r.emp_no ")
    rows = []
    if "leave_admin" in perms:
        rows = all_(leave_sql + "WHERE r.status IN ('PENDING_MANAGER','PENDING_HR')")
    elif me:
        rows = all_(leave_sql + "WHERE r.status = 'PENDING_MANAGER' AND r.approver_no = ?", (me["emp_no"],))
    for r in rows:
        items.append({"kind": "Leave", "icon": "plane", "who": r["name"], "at": r["created_at"],
                      "what": f"{r['kind_name']}, {r['days']:g} days from {r['start_date']}",
                      "stage": "Manager" if r["status"] == "PENDING_MANAGER" else "HR",
                      "href": url_for("leave.approvals")})
    if me:
        for r in all_(f"SELECT r.id, r.self_submitted_at, c.name cycle_name, c.manager_due, {NAME} name FROM reviews r "
                      f"JOIN review_cycles c ON c.id = r.cycle_id JOIN employees e ON e.emp_no = r.emp_no "
                      f"WHERE c.status = 'OPEN' AND r.status = 'MANAGER_REVIEW' AND r.reviewer_no = ?", (me["emp_no"],)):
            items.append({"kind": "Review", "icon": "star", "who": r["name"], "at": r["self_submitted_at"] or "",
                          "what": f"{r['cycle_name']}: ready for your rating"
                                  + (f", due {r['manager_due']}" if r["manager_due"] else ""),
                          "stage": "Manager", "href": url_for("evaluation.review", rid=r["id"])})
    if "evaluation_admin" in perms:
        for r in all_(f"SELECT r.id, r.self_submitted_at, c.name cycle_name, {NAME} name FROM reviews r "
                      f"JOIN review_cycles c ON c.id = r.cycle_id JOIN employees e ON e.emp_no = r.emp_no "
                      f"WHERE c.status = 'OPEN' AND r.status = 'MANAGER_REVIEW' AND r.reviewer_no IS NULL"):
            items.append({"kind": "Review", "icon": "star", "who": r["name"], "at": r["self_submitted_at"] or "",
                          "what": f"{r['cycle_name']}: no manager, HR rates", "stage": "HR",
                          "href": url_for("evaluation.review", rid=r["id"])})
    loan_sql = (f"SELECT l.id, l.amount, l.status, l.created_at, p.name product_name, {NAME} name FROM loan_requests l "
                f"JOIN loan_products p ON p.code = l.product JOIN employees e ON e.emp_no = l.emp_no ")
    loans = []
    if "loans_admin" in perms:
        loans = all_(loan_sql + "WHERE l.status IN ('PENDING_MANAGER','PENDING_HR','SETTLING')")
    elif me:
        loans = all_(loan_sql + "WHERE l.status = 'PENDING_MANAGER' AND l.approver_no = ?", (me["emp_no"],))
    for r in loans:
        items.append({"kind": r["product_name"], "icon": "hand-coins", "who": r["name"], "at": r["created_at"],
                      "what": f"{r['amount']:,.2f}" + (": receipts to check" if r["status"] == "SETTLING" else ""),
                      "stage": "Manager" if r["status"] == "PENDING_MANAGER" else "HR",
                      "href": url_for("loans.requests", status="SETTLING") if r["status"] == "SETTLING"
                      else url_for("loans.approvals")})
    if "documents_admin" in perms:
        for c in all_(f"SELECT c.*, {NAME} name FROM profile_changes c JOIN employees e ON e.emp_no = c.emp_no "
                      f"WHERE c.status = 'PENDING'"):
            items.append({"kind": "Details change", "icon": "user", "who": c["name"], "at": c["created_at"],
                          "what": f"{CHANGE_FIELDS.get(c['field'], c['field'])} to {_display(c['field'], c['new_value'])}",
                          "stage": "HR", "href": url_for("hr.changes")})
        for d in all_(f"SELECT d.*, {NAME} name FROM staff_documents d JOIN employees e ON e.emp_no = d.emp_no "
                      f"WHERE d.status = 'PENDING'"):
            items.append({"kind": "Document", "icon": "file", "who": d["name"], "at": d["created_at"],
                          "what": f"{d['doc_type']} to check", "stage": "HR", "href": url_for("hr.documents")})
    if "recruitment_admin" in perms:
        for v in all_("SELECT * FROM vacancies WHERE status = 'PENDING'"):
            items.append({"kind": "New post", "icon": "briefcase", "who": v["requested_by"] or "", "at": v["created_at"],
                          "what": f"{v['title']}, {v['openings']} post" + ("s" if v["openings"] > 1 else ""),
                          "stage": "HR", "href": url_for("recruitment.index")})
    if me or "recruitment_admin" in perms:   # interviews held, waiting for the hiring manager's (or HR's) feedback
        sql = ("SELECT i.id, i.at, c.id cid, c.first_name, c.surname, v.title FROM interviews i "
               "JOIN candidates c ON c.id = i.candidate_id JOIN vacancies v ON v.id = c.vacancy_id "
               "WHERE i.status = 'SCHEDULED' AND i.at <= ? AND c.stage NOT IN ('REJECTED','WITHDRAWN','HIRED') ")
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        rows = (all_(sql, (now,)) if "recruitment_admin" in perms
                else all_(sql + "AND v.hiring_manager = ?", (now, me["emp_no"])))
        for r in rows:
            items.append({"kind": "Interview feedback", "icon": "star", "who": f"{r['first_name']} {r['surname']}",
                          "at": r["at"], "what": f"{r['title']}: interviewed {r['at']}",
                          "stage": "HR" if "recruitment_admin" in perms else "Manager",
                          "href": url_for("recruitment.candidate", cid=r["cid"])})
    items.sort(key=lambda x: x["at"] or "")
    return items


@bp.route("/inbox")
@login_required
def inbox():
    return render_template("hr/inbox.html", items=inbox_items())
