"""Attendance (clock in and out, the register and the monthly summary) and company policies (publish, acknowledge)."""
import io
from datetime import date, timedelta

import pytest

from payroll import create_app
from payroll.db import connect

from test_hr import admin, first_sign_in, staff_setup  # noqa: F401


@pytest.fixture()
def app(tmp_path):
    return create_app({"DATABASE": str(tmp_path / "t.sqlite"), "TESTING": True, "TESTING_NO_CSRF": True})


def _last_weekday(before: date) -> date:
    d = before - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def test_attendance(app):
    staff_setup(app)                          # 002 reports to 001
    conn = connect(app.config["DATABASE"])
    s = app.test_client()
    first_sign_in(s, "002")
    s.post("/attendance/", data={"action": "in"})
    s.post("/attendance/", data={"action": "in"})          # a second clock-in keeps the first time
    s.post("/attendance/", data={"action": "out"})
    rows = conn.execute("SELECT * FROM attendance WHERE emp_no = '002'").fetchall()
    assert len(rows) == 1 and rows[0]["time_in"] and rows[0]["time_out"] and rows[0]["source"] == "Self"
    assert "Clocked in" in s.get("/me/").get_data(as_text=True)
    assert s.get("/attendance/register").status_code == 403
    assert s.get("/attendance/team").status_code == 403    # 002 has no team
    s.get("/logout")

    m = app.test_client()
    first_sign_in(m, "001")
    team = m.get("/attendance/team").get_data(as_text=True)
    assert "Kirui" in team and "Clocked in" not in team      # 002 clocked out already
    m.get("/logout")

    # HR corrects a past working day: late for 002, absent for nobody else on purpose
    day = _last_weekday(date.today())
    while conn.execute("SELECT 1 FROM public_holidays WHERE holiday_date = ?", (day.isoformat(),)).fetchone():
        day = _last_weekday(day)
    a = admin(app.test_client())
    r = a.post("/attendance/register", data={"action": "save", "day": day.isoformat(), "emp_no": ["002"],
                                              "in_002": "09:10", "out_002": "08:00"}, follow_redirects=True)
    assert "before the time in" in r.get_data(as_text=True)
    a.post("/attendance/register", data={"action": "save", "day": day.isoformat(), "emp_no": ["002"],
                                         "in_002": "09:10", "out_002": "17:40", "note_002": "Card reader down"})
    rec = conn.execute("SELECT * FROM attendance WHERE emp_no = '002' AND day = ?", (day.isoformat(),)).fetchone()
    assert (rec["time_in"], rec["source"], rec["note"]) == ("09:10", "HR", "Card reader down")
    page = a.get(f"/attendance/register?day={day.isoformat()}").get_data(as_text=True)
    assert "Late" in page and "Absent" in page                 # 002 late; others did not clock in
    csv = a.get(f"/attendance/summary?month={day:%Y-%m}&format=csv").get_data(as_text=True)
    line = next(x for x in csv.splitlines() if x.startswith("002,"))
    assert line.split(",")[4] == "1"                           # one late day
    assert a.get(f"/attendance/summary?month={day:%Y-%m}").status_code == 200
    # clearing both times removes the record
    a.post("/attendance/register", data={"action": "save", "day": day.isoformat(), "emp_no": ["002"],
                                         "in_002": "", "out_002": "", "note_002": ""})
    assert not conn.execute("SELECT 1 FROM attendance WHERE emp_no = '002' AND day = ?", (day.isoformat(),)).fetchone()
    a.post("/attendance/register", data={"action": "settings", "start_time": "09:00", "end_time": "17:00",
                                         "grace_minutes": "15", "saturday": "1"})
    assert conn.execute("SELECT start_time, saturday FROM attendance_settings").fetchone()[:] == ("09:00", 1)


def test_policies(app):
    staff_setup(app)
    conn = connect(app.config["DATABASE"])
    a = admin(app.test_client())
    a.post("/policies/", data={"action": "publish", "title": "Bad", "file": (io.BytesIO(b"x"), "x.exe")},
           content_type="multipart/form-data")
    a.post("/policies/", data={"action": "publish", "title": "Code of conduct", "category": "Code of conduct",
                               "version": "1", "needs_ack": "1", "file": (io.BytesIO(b"%PDF code"), "code.pdf")},
           content_type="multipart/form-data")
    assert [r[0] for r in conn.execute("SELECT title FROM policies")] == ["Code of conduct"]
    pid = conn.execute("SELECT id FROM policies").fetchone()[0]
    a.get("/logout")

    s = app.test_client()
    first_sign_in(s, "002")
    assert "1 policy" in s.get("/me/").get_data(as_text=True)
    assert s.get(f"/policies/{pid}/file").data == b"%PDF code"
    s.post("/policies/", data={"action": "ack", "id": pid})
    assert conn.execute("SELECT emp_no FROM policy_acks").fetchone()[0] == "002"
    assert "to read and acknowledge" not in s.get("/me/").get_data(as_text=True)
    assert s.post("/policies/", data={"action": "withdraw", "id": pid}).status_code == 403
    s.get("/logout")

    a = admin(app.test_client())
    page = a.get(f"/policies/{pid}").get_data(as_text=True)
    assert "Not yet read" in page and "Kirui" in page
    # a new version withdraws the old one; everyone acknowledges again
    a.post("/policies/", data={"action": "publish", "title": "Code of conduct", "version": "2", "needs_ack": "1",
                               "summary": "Updated", "replaces": pid}, content_type="multipart/form-data")
    assert conn.execute("SELECT active FROM policies WHERE id = ?", (pid,)).fetchone()[0] == 0
    s = app.test_client()
    s.post("/login", data={"username": "002", "password": "my-own-002"})
    assert "1 policy" in s.get("/me/").get_data(as_text=True)
