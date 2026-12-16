"""Security module: categories, users, permissions and the audit trail."""
import sqlite3

from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

from .auth import PERMISSIONS, requires, share_logins
from .db import STAFF_CATEGORY, all_, audit, current_company, get_db, one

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
            db.execute("UPDATE users SET password_hash = ?, category = ?, "
                       "must_change = CASE WHEN emp_no IS NULL THEN must_change ELSE 1 END WHERE code = ?",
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
                db.execute("INSERT INTO users (code, name, password_hash, category) VALUES (?,?,?,?)",
                           (code, name, generate_password_hash(pw), request.form.get("category")))
                audit("Add user", f"{code} {name}")
            except sqlite3.IntegrityError:
                flash("That code or name is in use.", "error")
        db.commit()
        share_logins()
        return redirect(url_for("security.users"))
    rows = all_("SELECT u.code, u.name, u.category, u.emp_no, u.company, c.description cat FROM users u "
                "LEFT JOIN security_categories c ON c.code = u.category ORDER BY u.emp_no IS NOT NULL, u.code")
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


@bp.route("/staff-logins", methods=["GET", "POST"])
@requires("security")
def staff_logins():
    """Self-service logins for staff of the company being worked in: the staff number is the user name."""
    db = get_db()
    comp = current_company()["code"]
    if request.method == "POST":
        action = request.form.get("action")
        pw = request.form.get("password", "")
        if action in ("create", "reset") and len(pw) < 8:
            flash("Type a temporary password of at least 8 characters. Staff must change it when they first sign in.",
                  "error")
            return redirect(url_for("security.staff_logins", **request.args))
        if action == "create":
            made, skipped = 0, []
            cat = request.form.get("category") or STAFF_CATEGORY[0]
            for emp_no in request.form.getlist("emp_no"):
                if not one("SELECT 1 FROM employees WHERE emp_no = ? AND terminated = 0", (emp_no,)):
                    continue
                try:
                    db.execute("INSERT INTO users (code, name, password_hash, category, emp_no, company, must_change) "
                               "VALUES (?,?,?,?,?,?,1)", (emp_no, emp_no, generate_password_hash(pw), cat, emp_no, comp))
                    made += 1
                except sqlite3.IntegrityError:
                    skipped.append(emp_no)
            audit("Create staff logins", f"{made} created")
            flash(f"{made} login(s) created." + (f" Already in use, skipped: {', '.join(skipped)}." if skipped else "")
                  + " Give each person their staff number and the temporary password.", "ok" if made else "error")
        elif action == "reset":
            code = request.form.get("code", "")
            db.execute("UPDATE users SET password_hash = ?, must_change = 1 WHERE code = ? AND emp_no IS NOT NULL",
                       (generate_password_hash(pw), code))
            audit("Reset staff password", code)
            flash("Temporary password set. They must change it at their next sign-in.", "ok")
        elif action in ("on", "off"):
            code = request.form.get("code", "")
            db.execute("UPDATE users SET active = ? WHERE code = ? AND emp_no IS NOT NULL", (1 if action == "on" else 0, code))
            audit("Switch staff login " + action, code)
        elif action == "link":
            code, emp_no = request.form.get("code", ""), request.form.get("link_emp_no", "").strip()
            if emp_no and not one("SELECT 1 FROM employees WHERE emp_no = ?", (emp_no,)):
                flash("No staff member has that number in this company.", "error")
            else:
                db.execute("UPDATE users SET emp_no = ?, company = ? WHERE code = ?", (emp_no or None, comp if emp_no else None, code))
                audit("Link login to staff record", f"{code} -> {emp_no or 'none'}")
        db.commit()
        share_logins()
        return redirect(url_for("security.staff_logins", **request.args))
    q = request.args.get("q", "").strip()
    show = request.args.get("show", "all")
    sql = ("SELECT e.emp_no, TRIM(e.first_name || ' ' || e.surname) name, e.designation, e.division, e.official_email, "
           "m.first_name || ' ' || m.surname manager, u.code login, u.active, u.must_change, u.category "
           "FROM employees e LEFT JOIN employees m ON m.emp_no = e.manager_no "
           "LEFT JOIN users u ON u.emp_no = e.emp_no AND u.company = ? WHERE e.terminated = 0")
    args: list = [comp]
    if q:
        sql += " AND (e.emp_no LIKE ? OR e.first_name LIKE ? OR e.surname LIKE ? OR e.designation LIKE ?)"
        args += [f"%{q}%"] * 4
    if show == "without":
        sql += " AND u.code IS NULL"
    elif show == "with":
        sql += " AND u.code IS NOT NULL"
    rows = all_(sql + " ORDER BY e.emp_no LIMIT 1000", args)
    others = all_("SELECT code, name, emp_no, company FROM users WHERE emp_no IS NULL OR company <> ? ORDER BY code", (comp,))
    return render_template("security/staff_logins.html", rows=rows, q=q, show=show, others=others,
                           cats=all_("SELECT * FROM security_categories ORDER BY code"), staff_cat=STAFF_CATEGORY[0])
