"""The side menu, grouped the way the Mindspace HR Portal groups its menu."""
from __future__ import annotations

from flask import g as flask_g, request, url_for


def nav_groups(perms: set[str]) -> list[dict]:
    def link(label, endpoint, icon, show=True, **kw):
        return {"label": label, "href": url_for(endpoint, **kw), "icon": icon, "show": show}

    has = lambda *keys: bool(perms & set(keys))  # noqa: E731
    me = flask_g.get("me")
    staff_only = flask_g.get("staff_only")
    has_team = bool(me) and bool(flask_g.get("my_team_count"))
    groups = [
        {"id": "me", "label": "My space", "links": [
            link("My home", "me.home", "home", bool(me)),
            link("Approvals inbox", "hr.inbox", "inbox", bool(me) or has("leave_admin", "evaluation_admin", "documents_admin", "loans_admin", "recruitment_admin")),
            link("Chat", "community.chat", "chat", bool(me)),
            link("Community", "community.index", "megaphone", True),
            link("My profile", "me.profile", "user", bool(me)),
            link("My documents", "hr.my_documents", "file", bool(me)),
            link("Advances and loans", "loans.mine", "hand-coins", bool(me)),
            link("My payslips", "me.payslips", "receipt", bool(me)),
            link("My tax card (P9A)", "me.p9a", "report", bool(me)),
            link("My leave", "leave.mine", "plane", bool(me)),
            link("My attendance", "attendance.mine", "clock", bool(me)),
            link("My team", "me.team", "users", has_team),
            link("Leave approvals", "leave.approvals", "check", has_team or has("leave_admin")),
            link("Team attendance", "attendance.team", "clock", has_team),
            link("Team calendar", "leave.team_calendar", "calendar", bool(me) or has("leave_admin")),
            link("My evaluation", "evaluation.mine", "star", bool(me)),
            link("Team reviews", "evaluation.team", "target", has_team),
            link("Jobs board", "recruitment.jobs", "briefcase", bool(me)),
            link("Policies", "policies.index", "book", bool(me) or has("policies_admin")),
            link("Ask for a new post", "recruitment.ask", "user-plus", has_team and not has("recruitment_admin")),
        ]},
        {"id": "attendance", "label": "Attendance", "links": [
            link("Attendance register", "attendance.register", "clock", has("attendance_admin")),
            link("Monthly summary", "attendance.summary", "report", has("attendance_admin")),
        ]},
        {"id": "recruitment", "label": "Recruitment", "links": [
            link("Vacancies", "recruitment.index", "briefcase", has("recruitment_admin")),
            link("Onboarding", "recruitment.onboarding", "check", has("recruitment_admin")),
        ]},
        {"id": "evaluation", "label": "Evaluation", "links": [
            link("Review cycles", "evaluation.cycles", "star", has("evaluation_admin")),
        ]},
        {"id": "leave", "label": "Leave", "links": [
            link("Leave requests", "leave.requests", "plane", has("leave_admin")),
            link("Leave balances", "leave.balances", "list", has("leave_admin")),
            link("Leave into payroll", "leave.payroll", "coins", has("leave_admin")),
            link("Public holidays", "leave.holidays", "calendar", has("leave_admin")),
            link("Leave types", "setup.table", "settings", has("leave_admin"), key="leave_kinds"),
        ]},
        {"id": "overview", "label": "Overview", "links": [
            link("Dashboard", "main.dashboard", "dashboard", not staff_only),
            link("Switch company", "main.choose_company", "swap", not staff_only),
            link("Group companies", "main.group", "building", has("reports")),
            link("HR analytics", "analytics.index", "chart", has("analytics")),
        ]},
        {"id": "people", "label": "People", "links": [
            link("Staff directory", "personnel.index", "users", has("employees", "employee_payroll")),
            link("Add staff member", "personnel.new", "user-plus", has("employees")),
            link("Reporting lines", "personnel.reporting", "network", has("employees")),
            link("Staff documents", "hr.documents", "file", has("documents_admin")),
            link("Details change requests", "hr.changes", "pen", has("documents_admin")),
            link("Import staff details", "personnel.import_staff", "upload", has("employees")),
        ]},
        {"id": "entries", "label": "Pay entries", "links": [
            link("Constant entries", "entries.entries", "pen", has("constant_entries"), kind="constant"),
            link("Non-constant entries", "entries.entries", "layers", has("nonconstant_entries"), kind="nonconstant"),
            link("Non-cash benefits", "entries.benefits", "gift", has("benefits_entry")),
            link("Batch entries", "entries.batch", "list", has("batch_entries")),
            link("Gratuity payments", "entries.gratuity", "award", has("gratuity")),
        ]},
        {"id": "payroll", "label": "Payroll", "links": [
            link("Run payroll", "routines.run", "play", has("process_payroll")),
            link("Close month", "routines.close", "lock", has("close_month")),
            link("Advances, loans and IOUs", "loans.requests", "hand-coins", has("loans_admin")),
            link("Loan types", "setup.table", "settings", has("loans_admin"), key="loan_products"),
            link("Payslips", "reports.show", "receipt", has("reports"), key="payslips"),
            link("Reports", "reports.index", "report", has("reports")),
        ]},
        {"id": "setup", "label": "Company setup", "links": [
            link("Company details", "setup.company", "building", has("company")),
            link("Monthly constants", "setup.constants", "settings", has("constants")),
            link("P.A.Y.E. rates", "setup.table", "percent", has("constants"), key="paye_rates"),
            link("N.H.I.F. rates", "setup.table", "percent", has("constants"), key="nhif_rates"),
            link("Past P.A.Y.E. rates", "setup.table", "history", has("constants"), key="paye_rates_history"),
            link("Past personal relief", "setup.table", "history", has("constants"), key="mpr_history"),
            link("Monthly tax payments", "setup.table", "receipt", has("constants"), key="tax_payments"),
            link("Earnings and deductions", "setup.table", "coins", has("ed_setup"), key="ed_types"),
            link("Non-cash benefit types", "setup.table", "gift", has("benefits"), key="benefit_types"),
            link("Pension schemes", "setup.table", "wallet", has("pensions"), key="pension_schemes"),
            link("Bank codes", "setup.table", "landmark", has("banks"), key="bank_codes"),
        ]},
        {"id": "structure", "label": "Company structure", "links": [
            link("Departments", "setup.table", "network", has("structure"), key="departments"),
            link("Sections", "setup.table", "network", has("structure"), key="sections"),
            link("Sub-sections", "setup.table", "network", has("structure"), key="subsections"),
            link("Positions", "setup.table", "briefcase", has("structure"), key="positions"),
            link("Grades", "setup.table", "layers", has("structure"), key="grades"),
            link("Leave schemes", "setup.table", "calendar", has("structure"), key="leave_types"),
            link("Districts", "setup.table", "pin", has("structure"), key="districts"),
            link("Ethnic groups", "setup.table", "users", has("structure"), key="ethnic_groups"),
        ]},
        {"id": "admin", "label": "Administration", "links": [
            link("Users", "security.users", "users", has("security")),
            link("Staff logins", "security.staff_logins", "user-plus", has("security")),
            link("Security categories", "security.categories", "shield", has("security")),
            link("Permissions", "security.permissions", "key", has("security")),
            link("Audit trail", "security.audit_trail", "history", has("security")),
            link("Change password", "auth.change_password", "lock"),
        ]},
    ]
    for g in groups:
        g["links"] = [lk for lk in g["links"] if lk["show"]]
        for lk in g["links"]:
            if lk["label"] == "Chat" and me:
                from .community import unread_messages
                lk["count"] = unread_messages(me["emp_no"])
            if lk["label"] == "Approvals inbox":
                from .hr import inbox_items
                lk["count"] = len(inbox_items())
    groups = [g for g in groups if g["links"]]

    # The link that best matches this page is the active one (longest match wins)
    here = request.full_path.rstrip("?")
    best, best_len = None, -1
    for g in groups:
        for lk in g["links"]:
            href = lk["href"]
            if href == "/":
                if request.path == "/" and best is None:
                    best, best_len = lk, 1
                continue
            if (here == href or here.startswith(href.rstrip("/") + "/") or here.startswith(href + "?")
                    or request.path == href) and len(href) > best_len:
                best, best_len = lk, len(href)
    for g in groups:
        g["active"] = any(lk is best for lk in g["links"])
        for lk in g["links"]:
            lk["active"] = lk is best
    return groups
