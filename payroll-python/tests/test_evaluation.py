"""Evaluation: HR opens a cycle; staff set goals and rate themselves; the manager rates; the staff member acknowledges."""
import pytest

from payroll import create_app
from payroll.db import connect

from test_hr import admin, first_sign_in, sign_in, staff_setup  # noqa: F401


@pytest.fixture()
def app(tmp_path):
    return create_app({"DATABASE": str(tmp_path / "t.sqlite"), "TESTING": True, "TESTING_NO_CSRF": True})


def test_review_cycle(app):
    staff_setup(app)                      # 002 reports to 001
    a = admin(app.test_client())
    r = a.post("/evaluation/cycles", data={"name": "Annual review 2026", "period_start": "2026-01-01",
                                           "period_end": "2026-12-31", "goals_weight": "40"}, follow_redirects=True)
    assert "for 2 staff" in r.get_data(as_text=True)
    conn = connect(app.config["DATABASE"])
    cid = conn.execute("SELECT id FROM review_cycles").fetchone()[0]
    rid = conn.execute("SELECT id FROM reviews WHERE emp_no = '002'").fetchone()[0]
    assert conn.execute("SELECT reviewer_no FROM reviews WHERE id = ?", (rid,)).fetchone()[0] == "001"
    crit = [x[0] for x in conn.execute("SELECT id FROM review_criteria WHERE cycle_id = ?", (cid,))]
    assert len(crit) == 8
    a.get("/logout")

    # staff: goals and self review
    s = app.test_client()
    first_sign_in(s, "002")
    assert s.get("/evaluation/").headers["Location"].endswith(f"/evaluation/review/{rid}")
    s.post(f"/evaluation/review/{rid}", data={"action": "add_goal", "title": "Close books by day 3", "weight": "60"})
    s.post(f"/evaluation/review/{rid}", data={"action": "add_goal", "title": "Train two juniors", "weight": "30"})
    goals = [x[0] for x in conn.execute("SELECT id FROM goals WHERE review_id = ? ORDER BY id", (rid,))]
    form = {"action": "submit_self", **{f"c{c}": "4" for c in crit}, **{f"g{gid}": "4" for gid in goals}}
    r = s.post(f"/evaluation/review/{rid}", data=form, follow_redirects=True)
    assert "add up to 90%" in r.get_data(as_text=True)
    s.post(f"/evaluation/review/{rid}", data={"action": "add_goal", "title": "Clean audit", "weight": "10"})
    goals = [x[0] for x in conn.execute("SELECT id FROM goals WHERE review_id = ? ORDER BY id", (rid,))]
    form = {"action": "submit_self", "self_comments": "Good year", **{f"c{c}": "4" for c in crit},
            **{f"g{gid}": "4" for gid in goals}}
    r = s.post(f"/evaluation/review/{rid}", data=form, follow_redirects=True)
    assert "sent to your manager" in r.get_data(as_text=True)
    assert conn.execute("SELECT status FROM reviews WHERE id = ?", (rid,)).fetchone()[0] == "MANAGER_REVIEW"
    # no more changes by the staff member; no access to other reviews or HR pages
    s.post(f"/evaluation/review/{rid}", data={"action": "add_goal", "title": "Late goal", "weight": "5"})
    assert conn.execute("SELECT COUNT(*) FROM goals WHERE review_id = ?", (rid,)).fetchone()[0] == 3
    other = conn.execute("SELECT id FROM reviews WHERE emp_no = '001'").fetchone()[0]
    assert s.get(f"/evaluation/review/{other}").status_code == 403
    assert s.get("/evaluation/cycles").status_code == 403
    s.get("/logout")

    # manager rates: goals 5,3,4 weighted 60/30/10 = 4.3; competencies all 3 = 3.0; final 0.4*4.3 + 0.6*3 = 3.52
    m = app.test_client()
    first_sign_in(m, "001")
    assert "Review now" in m.get("/evaluation/team").get_data(as_text=True)
    page = m.get(f"/evaluation/review/{rid}").get_data(as_text=True)
    assert "Good year" in page
    form = {"action": "submit_manager", "recommendation": "Salary increment", "strengths": "Reliable",
            **{f"m{c}": "3" for c in crit}, f"mg{goals[0]}": "5", f"mg{goals[1]}": "3", f"mg{goals[2]}": "4"}
    m.post(f"/evaluation/review/{rid}", data=form)
    row = conn.execute("SELECT * FROM reviews WHERE id = ?", (rid,)).fetchone()
    assert row["status"] == "COMPLETED"
    assert row["goals_score"] == pytest.approx(4.3) and row["competency_score"] == pytest.approx(3.0)
    assert row["final_score"] == pytest.approx(3.52) and row["rating"] == "Exceeds expectations"
    # the manager's own review: they are not their own reviewer
    assert m.post(f"/evaluation/review/{other}", data={"action": "skip_self"}).status_code == 403
    m.get("/logout")

    # the staff member sees the result and acknowledges it
    sign_in(s, "002", "my-own-002")
    page = s.get(f"/evaluation/review/{rid}").get_data(as_text=True)
    assert "3.52" in page and "Salary increment" in page
    s.post(f"/evaluation/review/{rid}", data={"action": "ack", "ack_comments": "Thank you"})
    assert conn.execute("SELECT ack_comments FROM reviews WHERE id = ?", (rid,)).fetchone()[0] == "Thank you"
    s.get("/logout")

    # HR: 001 has no manager, so HR skips the self review and rates; CSV; close
    sign_in(a, "admins", "admins")
    a.post(f"/evaluation/review/{other}", data={"action": "skip_self"})
    a.post(f"/evaluation/review/{other}", data={"action": "submit_manager", **{f"m{c}": "5" for c in crit}})
    assert conn.execute("SELECT rating FROM reviews WHERE id = ?", (other,)).fetchone()[0] == "Outstanding"
    csv = a.get(f"/evaluation/cycles/{cid}?format=csv").get_data(as_text=True)
    assert "Exceeds expectations" in csv and "Outstanding" in csv
    a.post(f"/evaluation/cycles/{cid}", data={"action": "close"})
    assert conn.execute("SELECT status FROM review_cycles WHERE id = ?", (cid,)).fetchone()[0] == "CLOSED"
    assert a.get(f"/evaluation/cycles/{cid}").status_code == 200
    assert a.get("/evaluation/cycles").status_code == 200
