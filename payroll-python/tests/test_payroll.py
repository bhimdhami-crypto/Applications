"""Checks the new engine against payslips saved by the original Payroll Plus, then drives the web app."""
import re

import pytest

from payroll import calc, create_app, rates

PAYE_2008 = [dict(band_from=1, band_to=10164, rate=10), dict(band_from=10165, band_to=19740, rate=15),
             dict(band_from=19741, band_to=29316, rate=20), dict(band_from=29317, band_to=38892, rate=25),
             dict(band_from=38893, band_to=9999999, rate=30)]
NHIF = [dict(band_from=f, band_to=t, amount=a) for f, t, a in
        [(1000, 1499, 30), (1500, 1999, 40), (5000, 5999, 120), (15000, 9999999, 320)]]
SETTINGS = dict(monthly_hrs=195, std_loan_int=8, nssf_rate=5, max_nssf=200, max_pension=20000, pension_perc=15,
                max_hosp=4000, max_ooi=8333, mpr=1162, insurance_rate=15, max_insurance=3000, round_down=1)
EDS = {1: dict(ed_no=1, description="Basic Pay", category="E", input_type="K", taxable=1, ratio=0, gl_code=None),
       3: dict(ed_no=3, description="Overtime @1.5", category="E", input_type="H", taxable=1, ratio=1.5, gl_code=None),
       12: dict(ed_no=12, description="Co-op Loan", category="L", input_type="K", taxable=0, ratio=18, gl_code=None),
       13: dict(ed_no=13, description="Co-op Shares", category="S", input_type="K", taxable=0, ratio=0, gl_code=None),
       15: dict(ed_no=15, description="Company Loan", category="L", input_type="K", taxable=1, ratio=0, gl_code=None)}
EMP = dict(emp_no="001", pays_paye=1, pays_nssf=1, pays_nhif=1, gets_mpr=1)


def tx(ed_no, amount=0, balance=0, units=0):
    return dict(id=ed_no, ed_no=ed_no, amount=amount, balance=balance, units=units)


def test_john_kamau_april_matches_original_payslip():
    # Original: taxable 69,813, tax 16,038, PAYE 14,876, deductions 19,441, net 30,559
    txs = [tx(1, 50000), tx(12, 1000, 3000), tx(13, 1000, 11000), tx(15, 2000, 2000)]
    r = calc.compute(EMP, txs, EDS, [dict(description="Car", amount=20000)], SETTINGS, PAYE_2008, NHIF)
    t = r.totals
    assert t["loan_benefit"] == pytest.approx(13.3333, abs=1e-3)
    assert t["taxable"] == 69813
    assert t["tax_charged"] == 16038
    assert t["paye"] == 14876
    assert (t["nssf"], t["nhif"]) == (200, 320)
    assert t["total_deductions"] == 19441
    assert t["net_pay"] == 30559
    interest = [ln for ln in r.lines if ln.description == "Co-op Loan interest"]
    assert interest and interest[0].amount == 45


def test_susan_kirui_matches_original():
    # Original: basic 100,000 -> PAYE 23,872, net 75,608; basic 20,000 -> tax 2,464, PAYE 1,302, net 18,178
    r = calc.compute(EMP, [tx(1, 100000)], EDS, [], SETTINGS, PAYE_2008, NHIF)
    assert (r.totals["paye"], r.totals["net_pay"]) == (23872, 75608)
    r = calc.compute(EMP, [tx(1, 20000)], EDS, [], SETTINGS, PAYE_2008, NHIF)
    assert (r.totals["tax_charged"], r.totals["paye"], r.totals["net_pay"]) == (2464, 1302, 18178)


def test_overtime_hours_and_overdrawn():
    r = calc.compute(EMP, [tx(1, 19500), tx(3, units=10)], EDS, [], SETTINGS, PAYE_2008, NHIF)
    assert r.totals["gross"] == 19500 + 10 * 100 * 1.5
    r = calc.compute(dict(EMP, pays_paye=0, pays_nhif=0, pays_nssf=0), [tx(1, 1000), tx(15, 3000, 5000)],
                     EDS, [], SETTINGS, PAYE_2008, NHIF)
    assert r.totals["net_pay"] == 0 and r.totals["overdrawn_cfwd"] == 2000


CURRENT = dict(SETTINGS, **rates.SETTINGS)
CURRENT_BANDS = [dict(band_from=f, band_to=t, rate=r) for f, t, r in rates.PAYE_BANDS]
EMP_NOW = dict(EMP, pays_housing_levy=1)


def test_current_rates_150k_matches_published_example():
    # Published 2026 example: gross 150,000 -> NSSF 6,480, SHIF 4,125, levy 2,250, taxable 137,145,
    # tax 35,926.85, PAYE 33,526.85, net 103,618.15
    r = calc.compute(EMP_NOW, [tx(1, 150000)], EDS, [], CURRENT, CURRENT_BANDS, [])
    t = r.totals
    assert (t["nssf"], t["nssf_tier1"], t["nssf_tier2"]) == (6480, 540, 5940)
    assert (t["nhif"], t["housing_levy"]) == (4125, 2250)
    assert t["taxable"] == 137145
    assert t["tax_charged"] == pytest.approx(35926.85)
    assert t["paye"] == pytest.approx(33526.85)
    assert t["net_pay"] == pytest.approx(103618.15)
    assert any(ln.description == "S.H.I.F." for ln in r.lines)


def test_p9a_card_follows_the_2025_kra_layout():
    from payroll.reports import p9a_row
    t = calc.compute(EMP_NOW, [tx(1, 150000)], EDS, [], CURRENT, CURRENT_BANDS, []).totals
    m = p9a_row(dict(t, period="2026-03"))
    assert (m["a"], m["d"], m["e1"], m["e2"], m["e3"], m["e"]) == (150000, 150000, 45000, 6480, 30000, 6480)
    assert (m["f"], m["g"], m["h"], m["i"]) == (2250, 4125, 0, 0)
    assert m["j"] == 12855 and m["k"] == 137145 and m["d"] - m["j"] == m["k"]
    assert m["l"] - m["m"] - m["n"] == pytest.approx(m["o"]) == pytest.approx(33526.85)
    assert p9a_row(dict(t, period="2024-06"))["e3"] == 20000
    # a month imported from Payroll Plus has the levy deducted but not stored
    old = p9a_row(dict(t, period="2025-01", housing_levy=0))
    assert old["f"] == 2250 and old["j"] == 12855


def test_current_rates_low_pay_tiers_and_shif_minimum():
    r = calc.compute(EMP_NOW, [tx(1, 10000)], EDS, [], CURRENT, CURRENT_BANDS, [])
    t = r.totals
    assert (t["nssf_tier1"], t["nssf_tier2"]) == (540, 60)
    assert t["nhif"] == 300                      # 2.75% is 275, below the 300 minimum
    assert t["paye"] == 0                        # tax under the 2,400 relief


def test_usd_staff_and_rounding_like_the_2025_program():
    # June 2025 rules as held by the later Payroll Plus: NSSF tiers 8,000 / 72,000, SHIF rounded up.
    june = dict(CURRENT, nssf_tier1_limit=8000, nssf_tier2_limit=72000, usd_rate=130)
    r = calc.compute(dict(EMP_NOW, currency="USD"), [tx(1, 5000)], EDS, [], june, CURRENT_BANDS, [])
    t = r.totals
    assert t["gross"] == 650000                              # 5,000 USD at 130
    assert (t["nssf_tier1"], t["nssf_tier2"]) == (480, 3840)
    assert t["nhif"] == 17875                                # 2.75% of 650,000
    assert t["housing_levy"] == 9750
    assert t["taxable"] == 618055
    assert t["paye"] == pytest.approx(2083.25 + 140300.1 + 38367.875 + 2400 - 2400)
    assert t["net_pay_fx"] == (650000 - t["total_deductions"]) // 130   # whole dollars
    r = calc.compute(EMP_NOW, [tx(1, 24990)], EDS, [], june, CURRENT_BANDS, [])
    assert (r.totals["nssf_tier2"], r.totals["nhif"]) == (1019, 688)    # 1,019.40 to nearest; 687.23 up
    assert r.totals["taxable"] == 22428                                 # 22,428.15


def test_coinage():
    assert calc.coinage(1786) == {1000: 1, 500: 1, 200: 1, 100: 0, 50: 1, 20: 1, 10: 1, 5: 1, 1: 1}


# ---------------------------------------------------------------- web app, end to end
@pytest.fixture()
def client(tmp_path):
    app = create_app({"DATABASE": str(tmp_path / "t.sqlite"), "TESTING": True})
    c = app.test_client()
    return c


def token(c, url):
    html = c.get(url).get_data(as_text=True)
    return re.search(r'name="_csrf" value="([^"]+)"', html).group(1)


def login(c):
    t = token(c, "/login")
    return c.post("/login", data={"username": "admins", "password": "admins", "_csrf": t}, follow_redirects=True)


def test_full_month(client):
    assert "Demo Company Ltd" in login(client).get_data(as_text=True)
    for url in ["/", "/employees/", "/employees/001", "/employees/new", "/setup/company", "/setup/constants",
                "/setup/ed_types", "/setup/bank_codes?q=barclays", "/setup/paye_rates", "/entries/constant",
                "/entries/nonconstant", "/entries/benefits", "/entries/batch", "/entries/gratuity",
                "/routines/run", "/routines/close", "/security/users", "/security/permissions",
                "/security/audit", "/reports/"]:
        assert client.get(url).status_code == 200, url

    t = token(client, "/routines/run")
    assert "processed for 2" in client.post("/routines/run", data={"_csrf": t},
                                            follow_redirects=True).get_data(as_text=True)
    slip = client.get("/reports/payslips?emp_from=001&emp_to=001").get_data(as_text=True)
    assert "28,980.25" in slip and "11,849.75" in slip and "Housing levy" in slip
    from payroll.reports import CATALOGUE
    for key in CATALOGUE:
        assert client.get(f"/reports/{key}?ed_no=1").status_code == 200, key
    csv = client.get("/reports/paye?format=csv").get_data(as_text=True)
    assert "11849.75" in csv
    p9 = client.get("/reports/p9a?year=2026").get_data(as_text=True)
    assert "TAX DEDUCTION CARD YEAR 2026" in p9 and "Social Health Insurance Fund (SHIF)" in p9
    p9csv = client.get("/reports/p9a?year=2026&format=csv").get_data(as_text=True)
    assert p9csv.startswith("Employee PIN,") and "O PAYE" in p9csv and ",Total," in p9csv

    # Close December: loans fall by the instalment, the company loan clears, savings grow, May opens.
    t = token(client, "/routines/close")
    r = client.post("/routines/close", data={"_csrf": t, "confirm": "2026-12"}, follow_redirects=True)
    assert "now 2027-01" in r.get_data(as_text=True)
    page = client.get("/entries/constant?emp_no=001").get_data(as_text=True)
    assert "2,000.00" in page and "12,000.00" in page and "<td>15 Company Loan" not in page


def test_user_without_permission_is_refused(client):
    t = token(client, "/login")
    client.post("/login", data={"username": "user", "password": "user", "_csrf": t})
    assert client.get("/routines/run").status_code == 403
    assert client.get("/").status_code == 200


def test_load_current_rates_button(client):
    login(client)
    t = token(client, "/setup/constants")
    r = client.post("/setup/constants/load-current", data={"_csrf": t}, follow_redirects=True)
    assert "Loaded the Kenyan statutory rates" in r.get_data(as_text=True)


def test_old_database_gets_new_columns(tmp_path):
    import sqlite3
    path = tmp_path / "old.sqlite"
    create_app({"DATABASE": str(path)})
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE settings DROP COLUMN shif_rate")
    conn.commit()
    conn.close()
    create_app({"DATABASE": str(path)})
    cols = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(settings)")}
    assert "shif_rate" in cols


def test_post_without_csrf_is_rejected(client):
    login(client)
    assert client.post("/routines/run", data={}).status_code == 400


def _staff_xlsx(path):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Employee Number", "Calling Name", "Middle Initials", "Surname", "Title", "NIC Number", "Birth Date",
               "Gender", "Joined Date", "Marital Status", "Designation", "Employment Type", "Contract End Date",
               "HR Status", "Location", "Mobile Number", "Company", "Division", "Employee Category"])
    import datetime as dt
    ws.append(["\xa0X001", "ANN", None, "TEST", "Ms.", "11111111", dt.datetime(1990, 1, 2), "FEMALE", dt.datetime(2020, 5, 1),
               "Unmarried", "IT SUPPORT", "Contract", dt.datetime(2030, 1, 1), "ACTIVE", "NAIROBI", "700000001",
               "MFI DOCUMENT SOLUTIONS LTD", "IT", "DS"])
    ws.append(["X002", "BEN", None, "SAMPLE", "Mr.", "22222222", None, "MALE", None, None, "DRIVER", "Permanent", None,
               "INACTIVE", "MOMBASA", None, "CORE-INFINITY", "TRANSPORT", None])
    ws.append(["001", "JOHN", None, "KAMAU", "Mr.", "99999999", None, "MALE", None, None, "ACCOUNTANT", "Permanent", None,
               "ACTIVE", "NAIROBI", None, "MFI TECHNOLOGY SOLUTIONS LTD", "FINANCE", "TS"])
    ws.append(["X003", "NO", None, "COMPANY", None, None, None, None, None, None, None, None, None, "ACTIVE", None, None,
               "SOMEONE ELSE LTD", None, None])
    wb.save(path)


def test_four_companies_shared_login_and_staff_import(tmp_path):
    app = create_app({"COMPANY_DIR": str(tmp_path / "companies"), "TESTING_NO_CSRF": True})
    codes = [c["code"] for c in app.config["COMPANIES"]]
    assert codes == ["DS", "MDS", "TS", "CI"]
    c = app.test_client()
    # sign in first, then choose the company
    r = c.post("/login", data={"username": "admins", "password": "admins"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/companies")
    assert "/companies" in c.get("/").headers["Location"]
    # any page asks for the company first, then comes back to where you were going
    r = c.get("/reports/p9a?year=2025")
    assert r.status_code == 302 and "/companies?next=" in r.headers["Location"]
    assert b'name="next" value="/reports/p9a?year=2025"' in c.get(r.headers["Location"]).data
    r = c.post("/switch-company", data={"company": "TS", "next": "/reports/p9a?year=2025"})
    assert r.headers["Location"].endswith("/reports/p9a?year=2025")
    with c.session_transaction() as s:
        s.pop("company")
    page = c.get("/companies").data
    assert all(n in page for n in (b"MFI Document Solutions Ltd.", b"Coreinfinity Solutions Ltd."))
    c.post("/switch-company", data={"company": "MDS"})
    assert b"MFI Managed Document Solutions Ltd." in c.get("/").data

    # a password change in one company works in all of them
    c.post("/change-password", data={"old": "admins", "new": "secret99", "again": "secret99"})
    c.get("/logout")
    assert c.post("/login", data={"username": "admins", "password": "secret99"}).status_code == 302
    c.post("/switch-company", data={"company": "CI"})
    assert b"Coreinfinity Solutions Ltd." in c.get("/").data

    # staff register: each row goes to its company; existing payroll staff keep pay details
    xlsx = tmp_path / "staff.xlsx"
    _staff_xlsx(xlsx)
    from payroll.staff_import import import_staff
    s = import_staff(str(xlsx), app.config["COMPANIES"])
    assert s["by_company"]["DS"]["added"] == 1 and s["by_company"]["CI"]["added"] == 1
    assert len(s["unknown_company"]) == 1
    from payroll.db import connect
    ds = connect(app.config["COMPANIES"][0]["path"])
    ann = ds.execute("SELECT * FROM employees WHERE emp_no = 'X001'").fetchone()
    assert (ann["designation"], ann["division"], ann["sex"], ann["marital_status"], ann["mobile"], ann["on_payroll"]) == \
        ("IT Support", "IT", "F", "Single", "0700000001", 0)
    ci = connect(app.config["COMPANIES"][3]["path"])
    assert ci.execute("SELECT terminated FROM employees WHERE emp_no = 'X002'").fetchone()[0] == 1

    # pages render for every company, and the group page lists all four
    c.post("/switch-company", data={"company": "DS"})
    page = c.get("/employees/?show=all").data
    assert b"X001" in page and b"Not on payroll" in page
    group = c.get("/group").data
    for name in (b"MFI Document Solutions Ltd.", b"Coreinfinity Solutions Ltd."):
        assert name in group
    # HR-only staff are left out of the payroll run
    c.post("/routines/run", data={})
    assert ds.execute("SELECT COUNT(*) FROM payroll_results WHERE emp_no = 'X001'").fetchone()[0] == 0


def test_old_single_database_becomes_ts(tmp_path):
    from payroll.db import init_db
    inst = tmp_path / "instance"
    inst.mkdir()
    init_db(str(inst / "payroll.sqlite"))  # demo data, as an install from before companies
    from payroll.companies import load_registry
    companies = load_registry(inst)
    ts = next(c for c in companies if c["code"] == "TS")
    from payroll.db import connect
    conn = connect(ts["path"])
    assert conn.execute("SELECT name FROM company").fetchone()[0] == "MFI Technology Solutions Ltd."
    assert conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0] > 0
    ds = connect(companies[0]["path"])
    assert ds.execute("SELECT COUNT(*) FROM employees").fetchone()[0] == 0
    assert ds.execute("SELECT COUNT(*) FROM users").fetchone()[0] == conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    assert not (inst / "payroll.sqlite").exists()


def test_test_data_covers_2025_and_2026_without_touching_real_data(tmp_path):
    import sqlite3
    from payroll.db import init_db
    from payroll.test_data import build
    (tmp_path / "real").mkdir()
    init_db(str(tmp_path / "real" / "TS.sqlite"))                 # demo staff, as the TS company
    demo = sqlite3.connect(tmp_path / "real" / "TS.sqlite")
    for t in ("payroll_results", "payslip_lines", "transactions_archive", "transactions"):
        demo.execute(f"DELETE FROM {t}")                           # no payroll history yet
    abroad = [r[0] for r in demo.execute("SELECT emp_no FROM employees ORDER BY emp_no LIMIT 3")]
    demo.executemany("UPDATE employees SET location = 'SRI LANKA' WHERE emp_no = ?", [(n,) for n in abroad])
    demo.commit()
    demo.close()
    app = create_app({"COMPANY_DIR": str(tmp_path / "real")})
    ts = next(c for c in app.config["COMPANIES"] if c["code"] == "TS")
    before = (tmp_path / "real" / "TS.sqlite").read_bytes()
    summary = build(app.config["COMPANIES"], tmp_path / "test", log=lambda *a: None)
    assert (tmp_path / "real" / "TS.sqlite").read_bytes() == before          # real data untouched
    conn = sqlite3.connect(tmp_path / "test" / "TS.sqlite")
    periods = [r[0] for r in conn.execute("SELECT DISTINCT period FROM payroll_results ORDER BY 1")]
    assert periods[0] <= "2025-01" and periods[-1] == "2026-12"
    assert conn.execute("SELECT year, month FROM settings").fetchone() == (2026, 12)
    assert summary["TS"]["payslips"] > 0
    # the NSSF tiers follow the law month by month: 9,000 x 6% = 540 from February 2026
    t1 = dict(conn.execute("SELECT period, MAX(nssf_tier1) FROM payroll_results GROUP BY period").fetchall())
    assert t1["2026-03"] == 540 and t1["2025-03"] == 480
    # staff abroad are paid in dollars and taxed, except one non-resident per company
    flags = conn.execute("SELECT currency, pays_paye, pays_nssf FROM employees WHERE location = 'SRI LANKA' "
                         "AND on_payroll = 1").fetchall()
    assert flags and all(f[0] == "USD" for f in flags)
    assert sum(1 for f in flags if f[1] == 0 and f[2] == 0) == 1
    # USD staff get no shilling allowances, so nobody's airtime or bike allowance runs into dollars x rate
    for db_ in ("DS", "MDS", "TS", "CI"):
        x = sqlite3.connect(tmp_path / "test" / f"{db_}.sqlite")
        assert x.execute("SELECT COALESCE(MAX(amount), 0) FROM payslip_lines WHERE description IN "
                         "('Airtime Allowance', 'Bike Allowance', 'HELB', 'Telephone Recoveries')").fetchone()[0] <= 5_000
    app2 = create_app({"COMPANY_DIR": str(tmp_path / "test"), "TEST_DATA": True, "TESTING_NO_CSRF": True})
    c = app2.test_client()
    assert b"TEST copy" in c.get("/login").data
    c.post("/login", data={"username": "admins", "password": "admins"})
    c.post("/switch-company", data={"company": "TS"})
    assert b"TEST DATA" in c.get("/").data
