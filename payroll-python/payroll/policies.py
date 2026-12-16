"""Company policies: HR publishes a policy with its document, staff read it and acknowledge it, and HR sees who has."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from uuid import uuid4

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, send_file, session, url_for
from werkzeug.utils import secure_filename

from .auth import login_required
from .db import all_, audit, current_company, get_db, one

bp = Blueprint("policies", __name__, url_prefix="/policies")

NAME = "TRIM(e.first_name || ' ' || COALESCE(e.middle_name || ' ', '') || e.surname)"
CATEGORIES = ["General", "Code of conduct", "Leave and attendance", "Pay and benefits", "Health and safety",
              "IT and data", "Disciplinary", "Recruitment", "Finance", "Other"]
FILE_TYPES = {".pdf", ".doc", ".docx"}
MAX_BYTES = 20 * 1024 * 1024


def _admin() -> bool:
    return "policies_admin" in g.perms


def _who() -> str:
    me = g.get("me")
    return f"{me['first_name']} {me['surname']}".title() if me else (session.get("user_name") or "")


def _folder() -> Path:
    p = Path(current_app.config["UPLOAD_DIR"]) / "policies" / current_company()["code"]
    p.mkdir(parents=True, exist_ok=True)
    return p


def unread_count(emp_no: str) -> int:
    return one("SELECT COUNT(*) n FROM policies p WHERE p.active = 1 AND p.needs_ack = 1 AND NOT EXISTS "
               "(SELECT 1 FROM policy_acks a WHERE a.policy_id = p.id AND a.emp_no = ?)", (emp_no,))["n"]


def _policy(pid):
    p = one("SELECT * FROM policies WHERE id = ?", (pid,))
    if not p or (not p["active"] and not _admin()):
        abort(404)
    return p


@bp.route("/", methods=["GET", "POST"])
@login_required
def index():
    me = g.get("me")
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "ack":
            if not me:
                abort(403)
            p = _policy(request.form.get("id", type=int))
            db.execute("INSERT OR IGNORE INTO policy_acks (policy_id, emp_no, acked_at) VALUES (?,?,?)",
                       (p["id"], me["emp_no"], datetime.now().strftime("%Y-%m-%d %H:%M")))
            audit("Acknowledge policy", p["title"], emp_no=me["emp_no"])
            flash(f"Thank you. You have acknowledged {p['title']}.", "ok")
        elif not _admin():
            abort(403)
        elif action == "publish":
            title = (request.form.get("title") or "").strip()
            f = request.files.get("file")
            stored = name = None
            if f and f.filename:
                ext = Path(f.filename).suffix.lower()
                f.stream.seek(0, 2)
                size = f.stream.tell()
                f.stream.seek(0)
                if ext not in FILE_TYPES or size > MAX_BYTES:
                    flash("Upload the policy as a PDF or Word document of at most 20 MB.", "error")
                    return redirect(url_for("policies.index"))
                stored, name = f"policy_{uuid4().hex[:16]}{ext}", secure_filename(f.filename) or f"policy{ext}"
                f.save(_folder() / stored)
            if not title or not (stored or (request.form.get("summary") or "").strip()):
                flash("Give the policy a title, and attach the document or write it out.", "error")
                return redirect(url_for("policies.index"))
            replaces = request.form.get("replaces", type=int)
            db.execute("INSERT INTO policies (title, category, version, summary, file_name, stored, needs_ack, published_by) "
                       "VALUES (?,?,?,?,?,?,?,?)",
                       (title, request.form.get("category") if request.form.get("category") in CATEGORIES else "General",
                        (request.form.get("version") or "").strip() or None, (request.form.get("summary") or "").strip() or None,
                        name, stored, 1 if request.form.get("needs_ack") else 0, _who()))
            if replaces:   # a new version: the old one is withdrawn, and everyone acknowledges again
                db.execute("UPDATE policies SET active = 0 WHERE id = ?", (replaces,))
            audit("Publish policy", title)
            flash(f"{title} is published.", "ok")
        elif action in ("withdraw", "restore"):
            p = _policy(request.form.get("id", type=int))
            db.execute("UPDATE policies SET active = ? WHERE id = ?", (1 if action == "restore" else 0, p["id"]))
            audit("Withdraw policy" if action == "withdraw" else "Restore policy", p["title"])
        db.commit()
        return redirect(url_for("policies.index"))
    acked = {r["policy_id"]: r["acked_at"] for r in all_("SELECT * FROM policy_acks WHERE emp_no = ?",
                                                           (me["emp_no"] if me else "",))}
    rows = all_("SELECT p.*, (SELECT COUNT(*) FROM policy_acks a WHERE a.policy_id = p.id) acks FROM policies p "
                + ("" if _admin() else "WHERE p.active = 1 ") + "ORDER BY p.active DESC, p.category, p.title")
    staff = one("SELECT COUNT(*) n FROM employees WHERE terminated = 0")["n"]
    return render_template("policies/index.html", rows=rows, acked=acked, me=me, admin=_admin(), staff=staff,
                           categories=CATEGORIES)


@bp.route("/<int:pid>/file")
@login_required
def file(pid):
    p = _policy(pid)
    if not p["stored"]:
        abort(404)
    path = _folder() / p["stored"]
    if not path.is_file():
        abort(404)
    return send_file(path, download_name=p["file_name"])


@bp.route("/<int:pid>")
@login_required
def show(pid):
    p = _policy(pid)
    me = g.get("me")
    acked = one("SELECT acked_at FROM policy_acks WHERE policy_id = ? AND emp_no = ?", (pid, me["emp_no"])) if me else None
    readers = pending = []
    if _admin():
        readers = all_(f"SELECT a.acked_at, e.emp_no, {NAME} name FROM policy_acks a JOIN employees e ON e.emp_no = a.emp_no "
                       f"WHERE a.policy_id = ? ORDER BY a.acked_at DESC", (pid,))
        pending = all_(f"SELECT e.emp_no, {NAME} name, d.description dept FROM employees e "
                       f"LEFT JOIN departments d ON d.code = e.department WHERE e.terminated = 0 AND e.emp_no NOT IN "
                       f"(SELECT emp_no FROM policy_acks WHERE policy_id = ?) ORDER BY e.first_name", (pid,))
    return render_template("policies/show.html", p=p, acked=acked, me=me, admin=_admin(), readers=readers,
                           pending=pending)
