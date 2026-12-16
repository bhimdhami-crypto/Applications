"""HR modules: staff self-service logins, reporting lines and My space."""
import pytest

from payroll import create_app


@pytest.fixture()
def app(tmp_path):
    return create_app({"DATABASE": str(tmp_path / "t.sqlite"), "TESTING": True, "TESTING_NO_CSRF": True})


def sign_in(c, user, pw):
    return c.post("/login", data={"username": user, "password": pw})


def admin(c):
    assert sign_in(c, "admins", "admins").status_code == 302
    return c


def staff_setup(app):
    """Admin: 002 reports to 001; both get logins with a temporary password; one month is processed and closed."""
    c = admin(app.test_client())
    c.post("/employees/reporting", data={"manager_no": "001", "emp_no": ["002"]})
    r = c.post("/security/staff-logins", data={"action": "create", "password": "short", "emp_no": ["001"]},
               follow_redirects=True)
    assert b"at least 8 characters" in r.data
    r = c.post("/security/staff-logins", data={"action": "create", "password": "Welcome-2026",
                                               "emp_no": ["001", "002"]}, follow_redirects=True)
    assert b"2 login(s) created" in r.data
    c.post("/routines/run", data={})
    c.post("/routines/close", data={"confirm": "2026-12"})
    c.get("/logout")
    return c


def first_sign_in(c, emp_no):
    r = sign_in(c, emp_no, "Welcome-2026")
    assert r.headers["Location"].endswith("/change-password")
    assert c.get("/me/").headers["Location"].endswith("/change-password")       # nothing else until it is changed
    r = c.post("/change-password", data={"old": "Welcome-2026", "new": f"my-own-{emp_no}", "again": f"my-own-{emp_no}"})
    assert r.headers["Location"].endswith("/me/")


def test_staff_self_service(app):
    staff_setup(app)
    c = app.test_client()
    first_sign_in(c, "002")
    home = c.get("/me/").get_data(as_text=True)
    assert "Hello" in home and "Latest payslip" in home
    # staff-only: no admin pages, no other staff, dashboard leads to My home
    assert c.get("/").headers["Location"].endswith("/me/")
    for url in ("/employees/", "/employees/001", "/reports/", "/routines/run", "/security/users", "/group"):
        assert c.get(url).status_code in (302, 403), url
    page = c.get("/me/payslips").get_data(as_text=True)
    assert "December 2026" in page
    slip = c.get("/me/payslips/2026-12").get_data(as_text=True)
    assert "PAYSLIP" in slip and "002" in slip and "001" not in slip.split("Staff no:")[1][:40]
    assert "TAX DEDUCTION CARD YEAR 2026" in c.get("/me/p9a").get_data(as_text=True)
    assert c.get("/me/team").status_code == 200
    # contact details and next of kin
    c.post("/me/profile", data={"action": "contact", "mobile": "0700 000 111"})
    c.post("/me/profile", data={"action": "add_kin", "name": "Grace W", "relationship": "Spouse", "is_emergency": "1"})
    prof = c.get("/me/profile").get_data(as_text=True)
    assert "0700 000 111" in prof and "Grace W" in prof
    c.get("/logout")

    # the manager sees their team
    m = app.test_client()
    first_sign_in(m, "001")
    assert "My team" in m.get("/me/").get_data(as_text=True)
    assert "002" in m.get("/me/team").get_data(as_text=True)


def test_switched_off_login_and_reset(app):
    a = staff_setup(app)
    admin(a)
    a.post("/security/staff-logins", data={"action": "off", "code": "002"})
    c = app.test_client()
    assert b"switched off" in sign_in(c, "002", "Welcome-2026").data
    a.post("/security/staff-logins", data={"action": "on", "code": "002"})
    a.post("/security/staff-logins", data={"action": "reset", "code": "002", "password": "Another-2026"})
    assert sign_in(c, "002", "Another-2026").headers["Location"].endswith("/change-password")


def test_admin_linked_to_staff_record_gets_my_space(app):
    a = admin(app.test_client())
    a.post("/security/staff-logins", data={"action": "link", "code": "01", "link_emp_no": "001"})
    page = a.get("/").get_data(as_text=True)
    assert "My space" in page and "Dashboard" in page
    assert a.get("/me/").status_code == 200
    assert a.get("/employees/").status_code == 200


def test_cannot_report_to_self(app):
    a = admin(app.test_client())
    a.post("/employees/reporting", data={"manager_no": "001", "emp_no": ["001", "002"]})
    from payroll.db import connect
    conn = connect(app.config["DATABASE"])
    rows = dict(conn.execute("SELECT emp_no, manager_no FROM employees").fetchall())
    assert rows["001"] is None and rows["002"] == "001"


def test_staff_login_in_a_group_stays_in_own_company(tmp_path):
    app = create_app({"COMPANY_DIR": str(tmp_path / "companies"), "TESTING": True, "TESTING_NO_CSRF": True})
    a = admin(app.test_client())
    a.post("/switch-company", data={"company": "CI"})
    a.post("/employees/new", data={"emp_no": "CI900", "first_name": "Amina", "surname": "Otieno",
                                   "employment_date": "2025-01-06", "category": "Permanent", "department": "01",
                                   "payment_type": "Bank", "currency": "KES"})
    r = a.post("/security/staff-logins", data={"action": "create", "password": "Welcome-2026", "emp_no": ["CI900"]},
               follow_redirects=True)
    assert b"1 login(s) created" in r.data
    c = app.test_client()
    first_sign_in(c, "CI900")
    assert "Amina" in c.get("/me/").get_data(as_text=True)
    assert c.get("/companies").headers["Location"].endswith("/me/")
    c.post("/switch-company", data={"company": "DS"})                     # ignored: staff stay in their company
    assert "Amina" in c.get("/me/").get_data(as_text=True)
