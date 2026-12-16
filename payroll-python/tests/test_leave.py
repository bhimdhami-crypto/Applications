"""Leave: Kenyan holidays, day counting, the manager -> HR workflow, balances and unpaid leave into payroll."""
from datetime import date

import pytest

from payroll import create_app
from payroll import leave_rules as rules
from payroll.db import connect

from test_hr import admin, first_sign_in, sign_in, staff_setup  # noqa: F401


@pytest.fixture()
def app(tmp_path):
    return create_app({"DATABASE": str(tmp_path / "t.sqlite"), "TESTING": True, "TESTING_NO_CSRF": True})


def test_kenya_holidays():
    h = dict(rules.kenya_holidays(2026))
    assert h["2026-04-03"] == "Good Friday" and h["2026-04-06"] == "Easter Monday"
    assert "2026-06-01" in h and "2026-10-20" in h and "2026-12-12" in h
    # 2027: Christmas is a Saturday, Boxing Day a Sunday -> Monday 27th is the holiday
    h27 = dict(rules.kenya_holidays(2027))
    assert h27["2027-12-27"].startswith("Boxing Day (moved")
    # 2022: Christmas on a Sunday, Boxing Day Monday -> Christmas moves to Tuesday 27th
    h22 = dict(rules.kenya_holidays(2022))
    assert h22["2022-12-27"].startswith("Christmas Day (moved")
    assert rules.easter(2025) == date(2025, 4, 20)


def test_counting_and_balances(app):
    conn = connect(app.config["DATABASE"])
    annual = conn.execute("SELECT * FROM leave_kinds WHERE code = 'ANNUAL'").fetchone()
    mat = conn.execute("SELECT * FROM leave_kinds WHERE code = 'MATERNITY'").fetchone()
    # Mon 30 Mar to Fri 10 Apr 2026: 10 weekdays less Good Friday and Easter Monday
    days = rules.counted_days(conn, date(2026, 3, 30), date(2026, 4, 10), annual)
    assert len(days) == 8
    assert len(rules.counted_days(conn, date(2026, 3, 30), date(2026, 4, 10), mat)) == 12
    emp = dict(conn.execute("SELECT * FROM employees WHERE emp_no = '001'").fetchone())
    assert rules.entitlement(conn, annual, emp, 2026) == 21
    emp["employment_date"] = "2026-07-01"       # joined mid-year: 6 of 12 months
    assert rules.entitlement(conn, annual, emp, 2026) == 10.5
    emp["sex"] = "Male"
    assert not rules.kind_applies(mat, emp)


def test_leave_workflow(app):
    staff_setup(app)                       # 002 reports to 001; both have logins; Dec 2026 closed
    s = app.test_client()
    first_sign_in(s, "002")
    assert "Annual leave" in s.get("/leave/").get_data(as_text=True)
    # Mon 1 to Fri 5 Feb 2027 = 5 working days of annual leave, to the manager
    r = s.post("/leave/", data={"action": "apply", "kind": "ANNUAL", "start_date": "2027-02-01",
                                "end_date": "2027-02-05", "reason": "Family visit"}, follow_redirects=True)
    assert "5 days is sent to your manager" in r.get_data(as_text=True)
    assert s.get("/leave/count?kind=ANNUAL&start=2027-02-01&end=2027-02-07").json["days"] == 5
    # overlapping and over-balance requests are refused
    r = s.post("/leave/", data={"action": "apply", "kind": "ANNUAL", "start_date": "2027-02-04",
                                "end_date": "2027-02-08"}, follow_redirects=True)
    assert "overlaps" in r.get_data(as_text=True)
    r = s.post("/leave/", data={"action": "apply", "kind": "COMPASSIONATE", "start_date": "2027-03-01",
                                "end_date": "2027-03-12"}, follow_redirects=True)
    assert "at most 5 days" in r.get_data(as_text=True)
    # sick leave over 2 days needs a document
    r = s.post("/leave/", data={"action": "apply", "kind": "SICK", "start_date": "2027-03-01",
                                "end_date": "2027-03-03"}, follow_redirects=True)
    assert "Attach a document" in r.get_data(as_text=True)
    # staff cannot reach the HR pages
    for url in ("/leave/requests", "/leave/balances", "/leave/holidays", "/leave/payroll", "/setup/leave_kinds"):
        assert s.get(url).status_code == 403, url
    s.get("/logout")

    # the manager approves; annual leave needs no HR step
    m = app.test_client()
    first_sign_in(m, "001")
    page = m.get("/leave/approvals").get_data(as_text=True)
    assert "Family visit" in page
    conn = connect(app.config["DATABASE"])
    rid = conn.execute("SELECT id FROM leave_requests WHERE emp_no = '002'").fetchone()[0]
    r = m.post("/leave/approvals", data={"id": rid, "action": "decline"}, follow_redirects=True)
    assert "Say why" in r.get_data(as_text=True)
    m.post("/leave/approvals", data={"id": rid, "action": "approve", "note": "Enjoy"})
    assert conn.execute("SELECT status FROM leave_requests WHERE id = ?", (rid,)).fetchone()[0] == "APPROVED"
    cal = m.get("/leave/calendar?month=2027-02").get_data(as_text=True)
    assert "Annual leave" in cal
    # unpaid leave needs HR after the manager
    m.get("/logout")
    s = app.test_client()
    sign_in(s, "002", "my-own-002")
    s.post("/leave/", data={"action": "apply", "kind": "UNPAID", "start_date": "2027-01-11", "end_date": "2027-01-13"})
    rid2 = conn.execute("SELECT id FROM leave_requests WHERE kind = 'UNPAID'").fetchone()[0]
    s.get("/logout")
    sign_in(m, "001", "my-own-001")
    m.post("/leave/approvals", data={"id": rid2, "action": "approve"})
    assert conn.execute("SELECT status FROM leave_requests WHERE id = ?", (rid2,)).fetchone()[0] == "PENDING_HR"
    # the manager is not HR: no second approval
    assert m.post("/leave/approvals", data={"id": rid2, "action": "approve"}).status_code == 403
    m.get("/logout")

    # HR approves, sees balances and posts the unpaid days into January's payroll
    a = admin(app.test_client())
    assert "Waiting for HR" in a.get("/leave/approvals").get_data(as_text=True)
    a.post("/leave/approvals", data={"id": rid2, "action": "approve"})
    assert conn.execute("SELECT status FROM leave_requests WHERE id = ?", (rid2,)).fetchone()[0] == "APPROVED"
    bal = a.get("/leave/balances?year=2027").get_data(as_text=True)
    assert "<strong>16</strong>" in bal                       # 21 - 5 annual days
    a.post("/leave/balances", data={"emp_no": "002", "kind": "ANNUAL", "year": "2027", "days": "2",
                                    "reason": "Opening balance"})
    assert "<strong>18</strong>" in a.get("/leave/balances?year=2027&q=002").get_data(as_text=True)
    pay = a.get("/leave/payroll").get_data(as_text=True)
    assert "2027-01-11" in pay and "Not posted" in pay
    a.post("/leave/payroll", data={"action": "create_ed", "days_divisor": "22"})
    ed = conn.execute("SELECT deduction_ed FROM leave_settings").fetchone()[0]
    a.post("/leave/payroll", data={"action": "post", "deduction_ed": ed, "days_divisor": "22"})
    basic = conn.execute("SELECT amount FROM transactions WHERE emp_no = '002' AND period = '2027-01' AND ed_no = 1"
                         ).fetchone()[0]
    amt = conn.execute("SELECT amount FROM transactions WHERE emp_no = '002' AND period = '2027-01' AND ed_no = ?",
                       (ed,)).fetchone()[0]
    assert amt == pytest.approx(-round(basic / 22 * 3, 2))
    assert "Posted" in a.get("/leave/payroll").get_data(as_text=True)
    # the payroll picks it up: gross falls by the same amount
    a.post("/routines/run", data={})
    gross = conn.execute("SELECT gross FROM payroll_results WHERE emp_no = '002' AND period = '2027-01'").fetchone()[0]
    dec = conn.execute("SELECT gross FROM payroll_results WHERE emp_no = '002' AND period = '2026-12'").fetchone()[0]
    assert gross == pytest.approx(dec + amt, abs=1)
    # HR cancels the unpaid leave; posting again removes the entry
    a.post("/leave/requests", data={"action": "cancel", "id": rid2})
    a.post("/leave/payroll", data={"action": "post", "deduction_ed": ed, "days_divisor": "22"})
    assert not conn.execute("SELECT 1 FROM transactions WHERE emp_no = '002' AND period = '2027-01' AND ed_no = ?",
                            (ed,)).fetchone()


def test_hr_records_leave_and_holidays(app):
    a = admin(app.test_client())
    r = a.post("/leave/requests", data={"action": "record", "emp_no": "001", "kind": "SICK",
                                        "start_date": "2027-02-01", "end_date": "2027-02-10"}, follow_redirects=True)
    assert "Only 14 days" not in r.get_data(as_text=True) and "Recorded 8 days" in r.get_data(as_text=True)
    # sick leave: 7 full-pay days, then half pay -> 8th day is half pay in February
    conn = connect(app.config["DATABASE"])
    emp = conn.execute("SELECT * FROM employees WHERE emp_no = '001'").fetchone()
    cuts = rules.pay_cuts(conn, emp, "2027-02")
    assert sum(c["cut_days"] for c in cuts) == 0.5
    page = a.get("/leave/staff/001?year=2027").get_data(as_text=True)
    assert "Sick leave" in page and "6" in page
    # holidays page: add Kenya's 2030 holidays and a special one
    a.post("/leave/holidays", data={"action": "generate", "year": "2030"})
    assert conn.execute("SELECT COUNT(*) FROM public_holidays WHERE holiday_date LIKE '2030%'").fetchone()[0] >= 11
    a.post("/leave/holidays", data={"action": "add", "holiday_date": "2027-08-09", "name": "Election Day"})
    assert "Election Day" in a.get("/leave/holidays?year=2027").get_data(as_text=True)
    # Election day is then not counted as a working day
    assert a.get("/leave/count?emp_no=001&kind=ANNUAL&start=2027-08-09&end=2027-08-13").json["days"] == 4
    for url in ("/leave/requests", "/leave/balances", "/leave/payroll", "/leave/calendar", "/setup/leave_kinds",
                "/leave/approvals"):
        assert a.get(url).status_code == 200, url
