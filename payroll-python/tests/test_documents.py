"""Staff documents, details change requests, the staff file and the approvals inbox."""
import io

import pytest

from payroll import create_app
from payroll.db import connect

from test_hr import admin, first_sign_in, sign_in, staff_setup  # noqa: F401


@pytest.fixture()
def app(tmp_path):
    return create_app({"DATABASE": str(tmp_path / "t.sqlite"), "TESTING": True, "TESTING_NO_CSRF": True})


def upload(c, url, **data):
    data.setdefault("file", (io.BytesIO(b"%PDF-1.4 test"), "cert.pdf"))
    return c.post(url, data=data, content_type="multipart/form-data", follow_redirects=True)


def test_documents_changes_inbox(app):
    staff_setup(app)
    conn = connect(app.config["DATABASE"])
    s = app.test_client()
    first_sign_in(s, "002")
    r = upload(s, "/hr/me/documents", action="upload", doc_type="Academic certificate", title="BCom")
    assert "HR will check it" in r.get_data(as_text=True)
    r = upload(s, "/hr/me/documents", action="upload", doc_type="CV", file=(io.BytesIO(b"x"), "run.exe"))
    assert "Upload a PDF" in r.get_data(as_text=True)
    doc = conn.execute("SELECT * FROM staff_documents WHERE emp_no = '002'").fetchone()
    assert s.get(f"/hr/documents/{doc['id']}/file").data.startswith(b"%PDF")
    # ask to change the bank account, with a supporting document
    r = upload(s, "/hr/me/documents", action="change", field="bank_account", new_value="0123456789", reason="New account",
               doc_type="Bank details")
    assert "sent to HR" in r.get_data(as_text=True)
    r = s.post("/hr/me/documents", data={"action": "change", "field": "bank_account", "new_value": "1"}, follow_redirects=True)
    assert "already have a request" in r.get_data(as_text=True)
    assert s.post("/hr/me/documents", data={"action": "change", "field": "basic_pay", "new_value": "1"}).status_code == 302
    assert not conn.execute("SELECT 1 FROM profile_changes WHERE field = 'basic_pay'").fetchone()
    for url in ("/hr/documents", "/hr/changes", "/hr/staff/002"):
        assert s.get(url).status_code == 403, url
    s.get("/logout")

    # HR: inbox lists both, approve the change, check the document, upload an HR-only one
    a = admin(app.test_client())
    inbox = a.get("/hr/inbox").get_data(as_text=True)
    assert "Details change" in inbox and "Academic certificate to check" in inbox
    cid = conn.execute("SELECT id FROM profile_changes").fetchone()[0]
    a.post("/hr/changes", data={"id": cid, "action": "approve"})
    assert conn.execute("SELECT bank_account FROM employees WHERE emp_no = '002'").fetchone()[0] == "0123456789"
    a.post("/hr/documents", data={"id": doc["id"], "action": "verify"})
    assert conn.execute("SELECT status FROM staff_documents WHERE id = ?", (doc["id"],)).fetchone()[0] == "VERIFIED"
    upload(a, "/hr/staff/002", action="upload", doc_type="Disciplinary letter", hr_only="1")
    hidden = conn.execute("SELECT id FROM staff_documents WHERE hr_only = 1").fetchone()[0]
    page = a.get("/hr/staff/002").get_data(as_text=True)
    assert "Disciplinary letter" in page and "Academic certificate" in page and "Staff file" in page
    assert "Nothing is waiting" in a.get("/hr/inbox").get_data(as_text=True)
    a.get("/logout")

    # the staff member cannot see the HR-only document
    sign_in(s, "002", "my-own-002")
    mine = s.get("/hr/me/documents").get_data(as_text=True)
    assert "Disciplinary" not in mine and "Approved" in mine
    assert s.get(f"/hr/documents/{hidden}/file").status_code == 404
    s.get("/logout")

    # a manager's inbox shows their team's leave
    sign_in(s, "002", "my-own-002")
    s.post("/leave/", data={"action": "apply", "kind": "ANNUAL", "start_date": "2027-02-01", "end_date": "2027-02-02"})
    s.get("/logout")
    m = app.test_client()
    first_sign_in(m, "001")
    assert "Annual leave, 2 days" in m.get("/hr/inbox").get_data(as_text=True)


def test_uploads_stay_with_their_data(tmp_path):
    app = create_app({"DATABASE": str(tmp_path / "t.sqlite"), "TESTING": True})
    assert app.config["UPLOAD_DIR"] == str((tmp_path / "uploads").resolve())
    test_copy = create_app({"COMPANY_DIR": str(tmp_path / "test-data"), "TESTING": True})
    assert test_copy.config["UPLOAD_DIR"] == str(tmp_path / "test-data" / "uploads")
