"""Recruitment: a manager asks for a post, HR opens it, candidates are interviewed, offered and hired."""
import io
from pathlib import Path

import pytest

from payroll import create_app
from payroll.db import connect

from test_hr import admin, first_sign_in, staff_setup  # noqa: F401


@pytest.fixture()
def app(tmp_path):
    return create_app({"DATABASE": str(tmp_path / "t.sqlite"), "TESTING": True, "TESTING_NO_CSRF": True})


def test_post_to_hire(app):
    staff_setup(app)                         # 002 reports to 001
    conn = connect(app.config["DATABASE"])

    # 001 manages a team, so asks for a post
    m = app.test_client()
    first_sign_in(m, "001")
    r = m.post("/recruitment/request", data={"title": "Accounts assistant", "openings": "1", "category": "Permanent",
                                             "reason": "New post", "internal": "1"}, follow_redirects=True)
    assert "Say why the post is needed" in r.get_data(as_text=True)
    m.post("/recruitment/request", data={"title": "Accounts assistant", "openings": "1", "category": "Permanent",
                                         "reason": "New post", "internal": "1", "salary_min": "40000",
                                         "salary_max": "55000", "justification": "More invoices"})
    v = conn.execute("SELECT * FROM vacancies").fetchone()
    assert v["status"] == "PENDING" and v["hiring_manager"] == "001"
    assert m.get("/recruitment/").status_code == 302           # not HR: sent to their own requests
    m.get("/logout")

    # HR sees it in the inbox and opens it
    a = admin(app.test_client())
    assert "Accounts assistant" in a.get("/hr/inbox").get_data(as_text=True)
    a.post("/recruitment/", data={"action": "approve", "id": v["id"]})
    assert conn.execute("SELECT status FROM vacancies").fetchone()[0] == "OPEN"
    a.post(f"/recruitment/vacancy/{v['id']}", data={
        "action": "add", "first_name": "jane", "surname": "wanjiru", "phone": "0700000000", "source": "Advert",
        "cv": (io.BytesIO(b"%PDF-1.4 cv"), "jane cv.pdf")}, content_type="multipart/form-data")
    a.post(f"/recruitment/vacancy/{v['id']}", data={
        "action": "add", "first_name": "Bad", "surname": "File", "cv": (io.BytesIO(b"x"), "cv.exe")},
        content_type="multipart/form-data")
    assert conn.execute("SELECT COUNT(*) FROM candidates").fetchone()[0] == 1    # the .exe CV was refused
    a.get("/logout")

    # 002 sees the job on the jobs board and refers a friend
    s = app.test_client()
    first_sign_in(s, "002")
    assert "Accounts assistant" in s.get("/recruitment/jobs").get_data(as_text=True)
    s.post("/recruitment/jobs", data={"action": "refer", "vacancy_id": v["id"], "first_name": "Peter",
                                      "surname": "Otieno", "phone": "0711111111"})
    assert conn.execute("SELECT referred_by FROM candidates WHERE surname = 'Otieno'").fetchone()[0] == "002"
    assert s.get(f"/recruitment/vacancy/{v['id']}").status_code == 403
    s.get("/logout")

    jane = conn.execute("SELECT * FROM candidates WHERE surname = 'Wanjiru'").fetchone()
    peter = conn.execute("SELECT * FROM candidates WHERE surname = 'Otieno'").fetchone()
    a = admin(app.test_client())
    r = a.post(f"/recruitment/candidate/{peter['id']}", data={"action": "move", "stage": "REJECTED"},
               follow_redirects=True)
    assert "Say why" in r.get_data(as_text=True)
    a.post(f"/recruitment/candidate/{peter['id']}", data={"action": "move", "stage": "REJECTED",
                                                          "note": "No accounting experience"})
    a.post(f"/recruitment/candidate/{jane['id']}", data={"action": "move", "stage": "SHORTLISTED"})
    a.post(f"/recruitment/candidate/{jane['id']}", data={"action": "schedule", "at": "2026-01-05T10:00",
                                                         "mode": "In person", "panel": "John, HR"})
    assert conn.execute("SELECT stage FROM candidates WHERE id = ?", (jane["id"],)).fetchone()[0] == "INTERVIEW"
    a.get("/logout")

    # the hiring manager has an interview waiting for feedback, sees the CV and scores it
    m = app.test_client()
    m.post("/login", data={"username": "001", "password": "my-own-001"})
    assert "Interview feedback" in m.get("/hr/inbox").get_data(as_text=True)
    page = m.get(f"/recruitment/vacancy/{v['id']}").get_data(as_text=True)
    assert "Jane Wanjiru" in page and "Peter Otieno" not in page
    assert m.get(f"/recruitment/cv/{jane['id']}").data == b"%PDF-1.4 cv"
    iid = conn.execute("SELECT id FROM interviews").fetchone()[0]
    m.post(f"/recruitment/candidate/{jane['id']}", data={"action": "feedback", "iid": iid, "score": "4.5",
                                                         "recommendation": "Hire", "feedback": "Strong"})
    assert m.post(f"/recruitment/candidate/{jane['id']}", data={"action": "offer", "offer_salary": "1",
                                                                "offer_start": "2026-02-01"}).status_code == 403
    m.get("/logout")
    assert conn.execute("SELECT status, score FROM interviews").fetchone()[:] == ("DONE", 4.5)

    # HR offers, prints the letter and hires
    a = admin(app.test_client())
    a.post(f"/recruitment/candidate/{jane['id']}", data={"action": "offer", "offer_salary": "50000",
                                                         "offer_start": "2026-02-01"})
    letter = a.get(f"/recruitment/candidate/{jane['id']}/offer-letter").get_data(as_text=True)
    assert "50,000.00" in letter and "Accounts assistant" in letter
    r = a.post(f"/recruitment/candidate/{jane['id']}", data={"action": "hire", "emp_no": "001"}, follow_redirects=True)
    assert "already in use" in r.get_data(as_text=True)
    a.post(f"/recruitment/candidate/{jane['id']}", data={"action": "hire", "emp_no": "N900"})
    e = conn.execute("SELECT * FROM employees WHERE emp_no = 'N900'").fetchone()
    assert (e["first_name"], e["surname"], e["designation"], e["manager_no"], e["employment_date"]) == \
        ("JANE", "WANJIRU", "Accounts assistant", "001", "2026-02-01")
    assert conn.execute("SELECT status FROM vacancies").fetchone()[0] == "FILLED"
    doc = conn.execute("SELECT * FROM staff_documents WHERE emp_no = 'N900'").fetchone()
    assert doc["doc_type"] == "CV" and doc["status"] == "VERIFIED"
    assert (Path(app.config["UPLOAD_DIR"]) / "documents" / "MAIN" / doc["stored"]).read_bytes() == b"%PDF-1.4 cv"
    n = conn.execute("SELECT COUNT(*) FROM onboarding_tasks WHERE emp_no = 'N900'").fetchone()[0]
    assert n >= 8
    t = conn.execute("SELECT id FROM onboarding_tasks WHERE emp_no = 'N900' ORDER BY sort").fetchone()[0]
    a.post("/recruitment/onboarding", data={"action": "toggle", "id": t})
    assert f"1 of {n} done" in a.get("/recruitment/onboarding").get_data(as_text=True)
    for url in ("/recruitment/", f"/recruitment/vacancy/{v['id']}", f"/recruitment/candidate/{jane['id']}",
                "/recruitment/jobs", "/recruitment/request"):
        assert a.get(url).status_code == 200, url


def test_hire_starting_later_is_left_out_of_this_months_payroll(app):
    from payroll.service import run_payroll
    conn = connect(app.config["DATABASE"])
    with app.test_request_context():
        from payroll.db import current_period
        period = current_period()
        before = run_payroll()
    y, m = map(int, period.split("-"))
    later = f"{y + (m == 12)}-{m % 12 + 1:02d}-01"
    conn.execute("INSERT INTO employees (emp_no, first_name, surname, employment_date) VALUES ('N901', 'A', 'B', ?)", (later,))
    conn.execute("INSERT INTO employees (emp_no, first_name, surname, employment_date) VALUES ('N902', 'C', 'D', ?)",
                 (f"{period}-15",))
    conn.commit()
    with app.test_request_context():
        assert run_payroll() == before + 1          # N902 starts this month; N901 next month
