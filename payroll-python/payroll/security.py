"""Security module: categories, users, permissions and the audit trail."""
import sqlite3

from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

from .auth import PERMISSIONS, requires, share_logins
from .db import all_, audit, get_db, one

bp = Blueprint("security", __name__, url_prefix="/security")


@bp.route("/categories", methods=["GET", "POST"])
@requires("security")
def categories():
    db = get_db()
    if request.method == "POST":
        if request.form.get("delete"):
            code = request.form["delete"]
            if one("SELECT 1 FROM users WHERE category = ?", (code,)):
                flash("Move this category's users first.", "error")
            else:
                db.execute("DELETE FROM permissions WHERE category = ?", (code,))
                db.execute("DELETE FROM security_categories WHERE code = ?", (code,))
                audit("Delete security category", code)
                db.commit()
                share_logins()
        else:
            code, desc = request.form.get("code", "").strip(), request.form.get("description", "").strip()
            if code and desc:
                try:
                    db.execute("INSERT INTO security_categories VALUES (?,?)", (code, desc))
                    audit("Add security category", f"{code} {desc}")
                    db.commit()
                    share_logins()
                except sqlite3.IntegrityError:
                    flash("That code is in use.", "error")
        return redirect(url_for("security.categories"))
    return render_template("security/categories.html", rows=all_("SELECT * FROM security_categories ORDER BY code"))


@bp.route("/users", methods=["GET", "POST"])
@requires("security")
def users():
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        code = request.form.get("code", "").strip()
        if action == "delete":
            if code == g.user["code"]:
                flash("You cannot delete yourself.", "error")
            else:
                db.execute("DELETE FROM users WHERE code = ?", (code,))
                audit("Delete user", code)
        elif action == "reset":
            pw = request.form.get("password", "")
            if len(pw) < 6:
                flash("Passwords need at least 6 characters.", "error")
                return redirect(url_for("security.users"))
            db.execute("UPDATE users SET password_hash = ?, category = ? WHERE code = ?",
                       (generate_password_hash(pw), request.form.get("category"), code))
            audit("Reset user password", code)
        elif action == "category":
            db.execute("UPDATE users SET category = ? WHERE code = ?", (request.form.get("category"), code))
            audit("Change user category", code)
        else:
            name, pw = request.form.get("name", "").strip(), request.form.get("password", "")
            if not code or not name or len(pw) < 6:
                flash("Enter a code, a name and a password of at least 6 characters.", "error")
                return redirect(url_for("security.users"))
            try:
                db.execute("INSERT INTO users VALUES (?,?,?,?)",
                           (code, name, generate_password_hash(pw), request.form.get("category")))
                audit("Add user", f"{code} {name}")
            except sqlite3.IntegrityError:
                flash("That code or name is in use.", "error")
        db.commit()
        share_logins()
        return redirect(url_for("security.users"))
    rows = all_("SELECT u.code, u.name, u.category, c.description cat FROM users u "
                "LEFT JOIN security_categories c ON c.code = u.category ORDER BY u.code")
    return render_template("security/users.html", rows=rows, cats=all_("SELECT * FROM security_categories"))


@bp.route("/permissions", methods=["GET", "POST"])
@requires("security")
def permissions():
    db = get_db()
    cats = all_("SELECT * FROM security_categories ORDER BY code")
    admin = cats[0]["code"] if cats else None
    if request.method == "POST":
        for c in cats:
            if c["code"] == admin:
                continue       # the first category always keeps every permission
            for p in PERMISSIONS:
                db.execute("INSERT OR REPLACE INTO permissions VALUES (?,?,?)",
                           (c["code"], p, 1 if request.form.get(f"{c['code']}|{p}") else 0))
        audit("Change permissions")
        db.commit()
        share_logins()
        flash("Permissions saved.", "ok")
        return redirect(url_for("security.permissions"))
    have = {(r["category"], r["permission"]) for r in all_("SELECT * FROM permissions WHERE allowed = 1")}
    return render_template("security/permissions.html", cats=cats, perm_labels=PERMISSIONS, have=have, admin=admin)


@bp.route("/audit")
@requires("security")
def audit_trail():
    q = request.args.get("q", "").strip()
    sql, args = "SELECT * FROM audit_log", []
    if q:
        sql += " WHERE user LIKE ? OR action LIKE ? OR emp_no LIKE ? OR detail LIKE ?"
        args = [f"%{q}%"] * 4
    rows = all_(sql + " ORDER BY id DESC LIMIT 500", args)
    logins = all_("SELECT * FROM logins ORDER BY id DESC LIMIT 50")
    return render_template("security/audit.html", rows=rows, logins=logins, q=q)
