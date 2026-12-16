"""Salary advances, staff loans and IOUs: request, manager then HR approval, and recovery through the payroll."""
import pytest

from payroll import create_app
from payroll.db import connect

from test_hr import admin, first_sign_in, sign_in, staff_setup  # noqa: F401


@pytest.fixture()
def app(tmp_path):
    return create_app({"DATABASE": str(tmp_path / "t.sqlite"), "TESTING": True, "TESTING_NO_CSRF": True})


def set_ed(a, code, ed_no, conn):
    p = dict(conn.execute("SELECT * FROM loan_products WHERE code = ?", (code,)).fetchone())
    p["ed_no"] = ed_no
    data = {k: ("" if v is None else v) for k, v in p.items() if k not in ("active",)}
    if p["active"]:
        data["active"] = "1"
    a.post(f"/setup/loan_products/{code}/edit", data=data)


def test_advance_loan_iou(app):
    staff_setup(app)                         # 002 reports to 001; December 2026 closed, now January 2027
    conn = connect(app.config["DATABASE"])
    a = admin(app.test_client())
    set_ed(a, "ADVANCE", 7, conn)            # 7 Mid Month Advance (D)
    set_ed(a, "PERSONAL", 15, conn)          # 15 Company Loan (L)
    set_ed(a, "IOU", 19, conn)               # 19 Funeral Deduction (D), as a stand-in
    assert conn.execute("SELECT ed_no FROM loan_products WHERE code = 'PERSONAL'").fetchone()[0] == 15
    a.get("/logout")

    s = app.test_client()
    first_sign_in(s, "002")
    net = conn.execute("SELECT net_pay FROM payroll_results WHERE emp_no = '002' ORDER BY period DESC").fetchone()[0]
    r = s.post("/loans/", data={"action": "apply", "product": "ADVANCE", "amount": str(round(net * 0.6)),
                                "purpose": "School fees"}, follow_redirects=True)
    assert "at most 50% of net pay" in r.get_data(as_text=True)
    s.post("/loans/", data={"action": "apply", "product": "ADVANCE", "amount": "20000", "purpose": "School fees"})
    r = s.post("/loans/", data={"action": "apply", "product": "ADVANCE", "amount": "1000", "purpose": "Again"},
               follow_redirects=True)
    assert "Only one advance in any 3 months" in r.get_data(as_text=True)
    r = s.post("/loans/", data={"action": "apply", "product": "PERSONAL", "amount": "120000", "months": "48",
                                "purpose": "Car"}, follow_redirects=True)
    assert "at most 36 months" in r.get_data(as_text=True)
    s.post("/loans/", data={"action": "apply", "product": "PERSONAL", "amount": "120000", "months": "12",
                            "purpose": "Car repairs", "guarantor": "John"})
    s.post("/loans/", data={"action": "apply", "product": "IOU", "amount": "5000", "purpose": "Site visit fuel"})
    assert s.get("/loans/quote?product=PERSONAL&amount=120000&months=12").json["instalment"] == 10000
    assert s.get("/loans/requests").status_code == 403
    s.get("/logout")

    # the manager approves all three; then HR
    m = app.test_client()
    first_sign_in(m, "001")
    ids = [x[0] for x in conn.execute("SELECT id FROM loan_requests ORDER BY id")]
    assert "Car repairs" in m.get("/loans/approvals").get_data(as_text=True)
    for i in ids:
        m.post("/loans/approvals", data={"id": i, "action": "approve"})
    assert {x[0] for x in conn.execute("SELECT status FROM loan_requests")} == {"PENDING_HR"}
    m.get("/logout")
    sign_in(a, "admins", "admins")
    assert "Salary advance" in a.get("/hr/inbox").get_data(as_text=True)
    for i in ids:
        a.post("/loans/approvals", data={"id": i, "action": "approve"})
    tx = {r["ed_no"]: r for r in conn.execute(
        "SELECT * FROM transactions WHERE emp_no = '002' AND period = '2027-01'").fetchall()}
    assert tx[7]["amount"] == 20000 and tx[7]["constant"] == 0           # advance: one-off deduction
    assert tx[15]["amount"] == 10000 and tx[15]["balance"] == 120000 and tx[15]["constant"] == 1
    st = dict(conn.execute("SELECT product, status FROM loan_requests").fetchall())
    assert st == {"ADVANCE": "CLOSED", "PERSONAL": "RUNNING", "IOU": "APPROVED"}

    # the payroll takes both off; closing the month carries the loan forward with a lower balance
    a.post("/routines/run", data={})
    res = conn.execute("SELECT * FROM payroll_results WHERE emp_no = '002' AND period = '2027-01'").fetchone()
    dec = conn.execute("SELECT * FROM payroll_results WHERE emp_no = '002' AND period = '2026-12'").fetchone()
    assert res["total_deductions"] >= dec["total_deductions"] + 30000 - 1
    a.post("/routines/close", data={"confirm": "2027-01"})
    nxt = conn.execute("SELECT * FROM transactions WHERE emp_no = '002' AND period = '2027-02' AND ed_no = 15").fetchone()
    assert nxt["balance"] == 110000 and nxt["amount"] == 10000
    assert not conn.execute("SELECT 1 FROM transactions WHERE emp_no = '002' AND period = '2027-02' AND ed_no = 7").fetchone()
    a.get("/logout")

    # IOU: staff settles with 3,000 spent and 1,000 returned; HR confirms; 1,000 comes off pay
    sign_in(s, "002", "my-own-002")
    iou = conn.execute("SELECT id FROM loan_requests WHERE product = 'IOU'").fetchone()[0]
    s.post("/loans/", data={"action": "settle", "id": iou, "spent": "3000", "returned": "1000"})
    assert conn.execute("SELECT status FROM loan_requests WHERE id = ?", (iou,)).fetchone()[0] == "SETTLING"
    s.get("/logout")
    sign_in(a, "admins", "admins")
    a.post("/loans/requests", data={"action": "settle_iou", "id": iou})
    row = conn.execute("SELECT * FROM loan_requests WHERE id = ?", (iou,)).fetchone()
    assert row["status"] == "CLOSED" and row["recovered"] == 1000
    assert conn.execute("SELECT amount FROM transactions WHERE emp_no = '002' AND period = '2027-02' AND ed_no = 19"
                        ).fetchone()[0] == 1000
    for url in ("/loans/requests", "/loans/requests?status=open", "/setup/loan_products", "/hr/inbox"):
        assert a.get(url).status_code == 200, url
