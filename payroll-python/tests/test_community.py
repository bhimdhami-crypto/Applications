"""Community (announcements, likes, comments, celebrations), chat between staff, and HR analytics."""
from datetime import date

import pytest

from payroll import create_app
from payroll.db import connect

from test_hr import admin, first_sign_in, staff_setup  # noqa: F401


@pytest.fixture()
def app(tmp_path):
    return create_app({"DATABASE": str(tmp_path / "t.sqlite"), "TESTING": True, "TESTING_NO_CSRF": True})


def test_community_and_chat(app):
    staff_setup(app)                              # 001 and 002 have logins
    conn = connect(app.config["DATABASE"])
    today = date.today()
    conn.execute("UPDATE employees SET date_of_birth = ? WHERE emp_no = '002'", (f"1990-{today:%m-%d}",))
    conn.execute("UPDATE employees SET employment_date = ? WHERE emp_no = '001'", (f"2019-{today:%m}-01",))
    conn.commit()

    a = admin(app.test_client())
    a.post("/community", data={"action": "post", "title": "Staff party", "kind": "Event", "body": "Friday at 4",
                               "event_on": today.isoformat()})
    pid = conn.execute("SELECT id FROM posts").fetchone()[0]
    a.get("/logout")

    s = app.test_client()
    first_sign_in(s, "002")
    page = s.get("/community").get_data(as_text=True)
    assert "Staff party" in page and "Today" in page and f"{today.year - 2019} years" in page
    assert s.post("/community", data={"action": "post", "body": "Not HR"}).status_code == 403
    s.post("/community", data={"action": "like", "id": pid})
    s.post("/community", data={"action": "comment", "id": pid, "body": "See you there"})
    assert conn.execute("SELECT COUNT(*) FROM post_likes").fetchone()[0] == 1
    s.post("/community", data={"action": "like", "id": pid})              # a second click takes the like back
    assert conn.execute("SELECT COUNT(*) FROM post_likes").fetchone()[0] == 0
    assert conn.execute("SELECT who FROM post_comments").fetchone()[0] == "002"

    # chat: 002 writes to 001; 001 sees an unread count, reads it, and replies
    s.post("/chat/001", data={"body": "Hello <b>John</b>"})
    s.get("/logout")
    m = app.test_client()
    first_sign_in(m, "001")
    assert '<span class="nav-count">1</span>' in m.get("/me/").get_data(as_text=True)
    page = m.get("/chat/002").get_data(as_text=True)
    assert "Hello &lt;b&gt;John&lt;/b&gt;" in page                     # shown as text, never as markup
    assert conn.execute("SELECT read_at FROM messages").fetchone()[0]
    m.post("/chat/002", data={"body": "Hi Susan"})
    last = conn.execute("SELECT MIN(id) FROM messages").fetchone()[0]
    rows = m.get(f"/chat/002/since/{last}").json
    assert [r["body"] for r in rows] == ["Hi Susan"] and rows[0]["mine"]
    assert m.get("/chat/001").status_code == 404                         # not to oneself
    assert m.get("/analytics/").status_code == 403
    m.get("/logout")
    # someone else's conversation is not visible: 003 is not part of it
    assert conn.execute("SELECT COUNT(*) FROM messages WHERE sender = '003' OR recipient = '003'").fetchone()[0] == 0


def test_analytics(app):
    staff_setup(app)
    conn = connect(app.config["DATABASE"])
    conn.execute("UPDATE employees SET sex = 'F' WHERE emp_no = '002'")
    conn.execute("UPDATE employees SET sex = 'M' WHERE emp_no = '001'")
    conn.commit()
    a = admin(app.test_client())
    page = a.get("/analytics/").get_data(as_text=True)
    assert "Headcount" in page and "Women" in page and "Gross pay by payroll month" in page
    n = conn.execute("SELECT COUNT(*) FROM employees WHERE terminated = 0").fetchone()[0]
    assert f'<div class="kpi-value">{n}</div>' in page
