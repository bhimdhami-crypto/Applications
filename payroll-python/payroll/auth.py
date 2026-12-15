"""Sign-in, sign-out and permission checks."""
from __future__ import annotations

import functools

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import audit, current_company, get_db, one

bp = Blueprint("auth", __name__)

# permission key -> label (what a security category can be allowed to do)
PERMISSIONS = {
    "company": "Company details",
    "structure": "Company structure, positions, grades, leave, districts",
    "constants": "Monthly constants, statutory rates, tax payments",
    "ed_setup": "Earnings and deductions setup",
    "benefits": "Non-cash benefit types",
    "pensions": "Pension schemes",
    "banks": "Bank codes",
    "employees": "Employment details",
    "employee_payroll": "Employee payroll details",
    "constant_entries": "Constant entries",
    "nonconstant_entries": "Non-constant entries",
    "benefits_entry": "Non-cash benefits entry",
    "batch_entries": "Batch entries",
    "gratuity": "Gratuity payments",
    "process_payroll": "Run payroll",
    "close_month": "Close month",
    "security": "Security categories, users and permissions",
    "reports": "Reports",
}
ALL_PERMISSIONS = list(PERMISSIONS)


def load_user():
    g.user = None
    g.perms = set()
    code = session.get("user_code")
    if code:
        g.user = one("SELECT * FROM users WHERE code = ?", (code,))
        if g.user:
            g.perms = {r["permission"] for r in get_db().execute(
                "SELECT permission FROM permissions WHERE category = ? AND allowed = 1", (g.user["category"],))}


def login_required(view):
    @functools.wraps(view)
    def wrapped(*a, **kw):
        if g.user is None:
            return redirect(url_for("auth.login", next=request.path))
        return view(*a, **kw)
    return wrapped


def requires(perm: str):
    def deco(view):
        @functools.wraps(view)
        @login_required
        def wrapped(*a, **kw):
            if perm not in g.perms:
                abort(403)
            return view(*a, **kw)
        return wrapped
    return deco


@bp.route("/login", methods=["GET", "POST"])
def login():
    from flask import current_app
    companies = current_app.config["COMPANIES"]
    if request.method == "POST":
        code = request.form.get("company") or session.get("company") or companies[0]["code"]
        if not any(c["code"] == code for c in companies):
            code = companies[0]["code"]
        session["company"] = code
        name = request.form.get("username", "").strip()
        user = one("SELECT * FROM users WHERE name = ? COLLATE NOCASE OR code = ?", (name, name))
        if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
            session.clear()
            session["company"] = code
            session["user_code"] = user["code"]
            session["user_name"] = user["name"]
            db = get_db()
            cur = db.execute("INSERT INTO logins (user) VALUES (?)", (user["name"],))
            session["login_id"] = cur.lastrowid
            db.commit()
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("main.dashboard"))
        flash("Wrong user name or password.", "error")
    return render_template("login.html", selected=session.get("company") or companies[0]["code"])


@bp.route("/switch-company", methods=["POST"])
@login_required
def switch_company():
    """Work in another company of the group, with the same login."""
    from flask import current_app
    code = request.form.get("company", "")
    comp = next((c for c in current_app.config["COMPANIES"] if c["code"] == code), None)
    if not comp:
        abort(404)
    me = g.user["code"]
    session["company"] = code
    user = one("SELECT * FROM users WHERE code = ?", (me,))
    if not user:
        session.clear()
        flash(f"Your login is not set up in {comp['name']}. Sign in again.", "error")
        return redirect(url_for("auth.login"))
    flash(f"You are now working in {comp['name']}.", "ok")
    nxt = request.form.get("next", "")
    return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("main.dashboard"))


def share_logins():
    """Copy users, security categories and permissions from this company to the group's other companies."""
    from flask import current_app
    from .companies import sync_security
    get_db().commit()
    sync_security(current_app.config["COMPANIES"], current_company()["path"])


@bp.route("/logout")
def logout():
    if session.get("login_id"):
        db = get_db()
        db.execute("UPDATE logins SET logout_at = datetime('now','localtime') WHERE id = ?", (session["login_id"],))
        db.commit()
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        old, new, again = (request.form.get(k, "") for k in ("old", "new", "again"))
        if not check_password_hash(g.user["password_hash"], old):
            flash("Your current password is wrong.", "error")
        elif len(new) < 6:
            flash("The new password needs at least 6 characters.", "error")
        elif new != again:
            flash("The two new passwords differ.", "error")
        else:
            db = get_db()
            db.execute("UPDATE users SET password_hash = ? WHERE code = ?",
                       (generate_password_hash(new), g.user["code"]))
            audit("Change password", g.user["name"])
            db.commit()
            share_logins()
            flash("Password changed.", "ok")
            return redirect(url_for("main.dashboard"))
    return render_template("security/change_password.html")
