"""MFI Staff Management: staff records and payroll for the MFI group's companies, built with Flask and SQLite.
The payroll is a web version of the Payroll Plus desktop program."""
from __future__ import annotations

import os
import secrets
from pathlib import Path

from flask import Flask, abort, g, redirect, render_template, request, session, url_for
from markupsafe import Markup

from . import db as dbmod

APP_NAME = "MFI Staff Management"


def _secret_key(instance: Path) -> str:
    """A random key kept in the instance folder, so sessions survive restarts."""
    key_file = instance / "secret_key"
    if not key_file.exists():
        key_file.write_text(secrets.token_hex(32))
    return key_file.read_text().strip()


def create_app(config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    instance = Path(app.instance_path)
    instance.mkdir(parents=True, exist_ok=True)
    app.config.update(
        SECRET_KEY=os.environ.get("PAYROLL_SECRET_KEY") or _secret_key(instance),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    if config:
        app.config.update(config)

    # One database per company. An explicit DATABASE (tests, or PAYROLL_DB) runs a single company.
    from . import companies
    single = app.config.get("DATABASE") or os.environ.get("PAYROLL_DB")
    if single:
        dbmod.init_db(single)
        app.config["DATABASE"] = single
        app.config["COMPANIES"] = [{"code": "MAIN", "name": "", "db": single, "path": single}]
    else:
        app.config["COMPANIES"] = companies.load_registry(instance, app.config.get("COMPANY_DIR"))
    # Uploaded files sit next to the data they belong to: the test copy and tests never write into the real folder.
    if not app.config.get("UPLOAD_DIR"):
        if single:
            app.config["UPLOAD_DIR"] = str(Path(single).resolve().parent / "uploads")
        elif app.config.get("COMPANY_DIR"):
            app.config["UPLOAD_DIR"] = str(Path(app.config["COMPANY_DIR"]) / "uploads")
        else:
            app.config["UPLOAD_DIR"] = str(instance / "uploads")
    app.teardown_appcontext(dbmod.close_db)

    from . import (analytics, attendance, auth, community, entries, evaluation, hr, leave, loans, main, me, personnel, policies, recruitment, reports, routines,
                   security, setup)
    app.before_request(auth.load_user)

    @app.before_request
    def self_service():
        """Staff-only logins stay in their own company; a temporary password must be changed first."""
        u = getattr(g, "user", None)
        g.me = None
        g.staff_only = False
        if not u:
            return None
        if request.endpoint in ("auth.logout", "static"):
            return None
        g.staff_only = auth.is_staff_only(u)
        if g.staff_only and session.get("company") != u["company"]:
            session["company"] = u["company"]
            dbmod.close_db()
        if u["emp_no"] and (u["company"] == dbmod.current_company()["code"]):
            g.me = dbmod.one("SELECT * FROM employees WHERE emp_no = ?", (u["emp_no"],))
            if g.me:
                g.my_team_count = dbmod.one("SELECT COUNT(*) n FROM employees WHERE manager_no = ? AND terminated = 0",
                                            (u["emp_no"],))["n"]
        if u["must_change"] and request.endpoint != "auth.change_password":
            return redirect(url_for("auth.change_password"))
        return None

    @app.before_request
    def require_company():
        """In a group, every page works in a company the user picked after signing in."""
        if (getattr(g, "user", None) and len(app.config["COMPANIES"]) > 1 and "company" not in session
                and request.method == "GET" and request.endpoint
                and request.endpoint not in ("main.choose_company", "main.group", "static")
                and not request.endpoint.startswith("auth.")):
            return redirect(url_for("main.choose_company", next=request.full_path.rstrip("?")))

    def csrf_token():
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_hex(16)
        return session["_csrf"]

    @app.before_request
    def check_csrf():
        if request.method == "POST" and not app.config.get("TESTING_NO_CSRF"):
            if not secrets.compare_digest(request.form.get("_csrf", ""), session.get("_csrf", "-")):
                abort(400, "The form expired. Go back, reload the page and try again.")

    app.jinja_env.globals["csrf_token"] = csrf_token
    app.jinja_env.globals["csrf"] = lambda: Markup(f'<input type="hidden" name="_csrf" value="{csrf_token()}">')
    for mod in (auth, main, me, hr, leave, loans, evaluation, recruitment, attendance, policies, community, analytics, setup, personnel, entries, routines, security, reports):
        app.register_blueprint(mod.bp)

    @app.context_processor
    def globals_():
        perms = getattr(g, "perms", set())
        ctx = {"perms": perms, "user": getattr(g, "user", None), "can": lambda *keys: bool(perms & set(keys)),
               "companies": app.config["COMPANIES"], "app_name": APP_NAME}
        if getattr(g, "user", None):
            from .nav import nav_groups
            ctx["nav_groups"] = lambda: nav_groups(perms)
            s = dbmod.settings()
            ctx["period"] = f"{s['year']}-{s['month']:02d}"
            ctx["company"] = dbmod.one("SELECT * FROM company WHERE id = 1")
            ctx["current_company"] = dbmod.current_company()
            ctx["company_chosen"] = "company" in session or len(app.config["COMPANIES"]) == 1
        return ctx

    @app.template_filter("initials")
    def initials(name):
        parts = [p for p in str(name or "").split() if p[:1].isalpha()]
        return "".join(p[0] for p in parts[:2]).upper() or "?"

    @app.template_filter("money")
    def money(v):
        if v in (None, ""):
            return ""
        return f"{float(v):,.2f}"

    @app.template_filter("month_name")
    def month_name(period):
        import calendar
        if not period:
            return ""
        y, m = period.split("-")
        return f"{calendar.month_name[int(m)]} {y}"

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template("error.html", code=403, message="Your security category does not allow this page."), 403

    @app.errorhandler(404)
    def not_found(_e):
        return render_template("error.html", code=404, message="That page or record does not exist."), 404

    return app
