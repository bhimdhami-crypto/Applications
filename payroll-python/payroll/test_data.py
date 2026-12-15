"""Build a TEST copy of the group's companies with made-up pay for every month of 2025 and 2026.

The staff come from the real company databases (names, designations, joining and leaving dates). Their
pay is invented, but spread so that every case the payroll has to handle comes up somewhere:

  * every P.A.Y.E. band (nil tax, 10%, 25%, 30%, 32.5%, 35%), pay below the NSSF Tier I limit and the
    SHIF minimum, pay above the NSSF Tier II ceiling
  * USD-paid staff, one non-resident per company with no Kenyan deductions, a P.A.Y.E.-exempt employee
  * overtime at 1.5 and 2.0, commissions, airtime, transport, car and bike allowances, house allowance
  * company loans and HELB with balances (and the loan fringe benefit), Sacco deductions, advances,
    absence deductions, deductions bigger than the pay (overdrawn, carried forward)
  * pension schemes (including one that hits the tax-free cap), insurance relief, owner-occupier interest,
    company housing, car and telephone non-cash benefits
  * staff joining mid-month (pro-rated first salary), staff leaving (notice and leave pay, entries stopped)
  * December bonuses, January 2026 increments with February arrears
  * the statutory changes in the period: NSSF tiers 7,000/36,000 (Jan 2025), 8,000/72,000 (Feb 2025),
    9,000/108,000 (Feb 2026), and a monthly USD rate

The real databases are only read. Everything is written to a separate folder.
"""
from __future__ import annotations

import calendar
import json
import random
import shutil
from datetime import date
from pathlib import Path

from . import db as dbmod

START, END = (2025, 1), (2026, 12)

# Pay bands (KES a month, basic pay): chosen from the designation, then varied per person
BANDS = [
    (("MANAGING DIRECTOR", "FINANCE DIRECTOR", "COUNTRY", "CHIEF", "CEO", "DIRECTOR"), (850_000, 1_400_000)),
    (("GENERAL MANAGER",), (520_000, 780_000)),
    (("MANAGER", "CONTROLLER", "HEAD"), (180_000, 450_000)),
    (("SENIOR",), (110_000, 220_000)),
    (("ACCOUNTANT", "ENGINEER", "PROGRAMMER", "ADMINISTRATOR", "ANALYST", "HR EXECUTIVE"), (55_000, 140_000)),
    (("EXECUTIVE", "CONSULTANT", "COORDINATOR", "CO-ORDINATOR", "TECHNICIAN", "SUPPORT ENGINEER", "OFFICER"), (32_400, 75_000)),
    (("DRIVER", "ELECTRICIAN", "OPERATOR", "CLERK", "RECEPTIONIST", "ASSISTANT", "SUPPORT"), (24_500, 32_000)),
    (("SECURITY", "GARDENER", "CLEANER", "TEA LADY", "MESSENGER"), (15_500, 23_500)),
    (("INTERN", "ATTACH", "CASUAL", "TRAINEE"), (6_500, 12_000)),
]
DEFAULT_BAND = (35_000, 90_000)

# NSSF tier limits in force for each month
def nssf_limits(y, m):
    if (y, m) < (2025, 2):
        return 7_000, 36_000
    if (y, m) < (2026, 2):
        return 8_000, 72_000
    return 9_000, 108_000


def _months():
    y, m = START
    while (y, m) <= END:
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def _band(designation: str):
    d = (designation or "").upper()
    for keys, band in BANDS:
        if any(k in d for k in keys):
            return band
    return DEFAULT_BAND


def _d(s):
    try:
        return date.fromisoformat(s[:10]) if s else None
    except ValueError:
        return None


class Profile:
    """The made-up pay of one employee, fixed by a random generator seeded with the staff number."""

    def __init__(self, emp: dict, company: str):
        r = self.r = random.Random(f"{company}:{emp['emp_no']}")
        self.emp_no = emp["emp_no"]
        desig = (emp.get("designation") or "").upper()
        self.usd = emp.get("currency") == "USD"
        self.abroad = (emp.get("location") or "").upper() == "SRI LANKA"
        self.nonresident = False                   # set for one employee abroad per company, in _fill_company
        lo, hi = _band(desig)
        self.basic = round(r.uniform(lo, hi), -2)
        if self.abroad or self.usd:
            self.usd = True
            self.basic = round(r.uniform(1_800, 7_500), -1)            # entered in US dollars
        self.house = round(self.basic * 0.15, 0) if r.random() < 0.35 and not self.usd else 0
        self.transport = r.choice([0, 0, 3_000, 5_000, 8_000]) if not self.usd else 0
        self.sales = any(k in desig for k in ("SALES", "BUSINESS DEVELOPMENT", "PRE-SALES"))
        self.technical = any(k in desig for k in ("ENGINEER", "TECHNICIAN", "DRIVER", "OPERATOR", "ELECTRICIAN"))
        # Amounts below are in shillings, so USD-paid staff get none of them (their entries are made in dollars)
        self.airtime = r.choice([1_000, 2_000, 3_000]) if self.sales and not self.usd else 0
        senior = self.basic >= 180_000 and not self.usd
        self.car_allowance = r.choice([0, 30_000, 50_000]) if senior else 0
        self.bike = 4_000 if "DRIVER" in desig and r.random() < 0.2 and not self.usd else 0
        self.car_benefit = r.choice([0, 25_000, 45_000]) if senior else 0
        self.phone_benefit = 3_000 if senior and r.random() < 0.5 else 0
        self.loan = (round(r.uniform(50_000, 600_000), -3), None) if r.random() < 0.12 and not self.usd else None
        self.helb = r.choice([1_500, 2_500, 4_000]) if r.random() < 0.06 and self.basic < 120_000 and not self.usd else 0
        self.sacco = (r.choice([20, 40, 80]) if self.usd else r.choice([2_000, 5_000, 10_000])) if r.random() < 0.2 else 0
        self.pension = None
        if not self.abroad and r.random() < 0.15:
            self.pension = "02" if senior and r.random() < 0.3 else "01"
        self.insurance = round(r.uniform(24_000, 150_000), -3) if r.random() < 0.1 and not self.abroad else 0
        self.ooi = 25_000 if senior and r.random() < 0.3 else 0
        self.housed = round(self.basic * 0.15, -2) if r.random() < 0.03 and not self.usd else 0
        self.paye_exempt = False
        self.full_from = None

    def employee_fields(self) -> dict:
        f = {"on_payroll": 1, "currency": "USD" if self.usd else "KES", "pays_paye": 1, "pays_nssf": 1,
             "pays_nhif": 1, "pays_housing_levy": 1, "gets_mpr": 1, "pensionable": 0, "pension_code": None,
             "insurance_relief": 0, "annual_premiums": 0, "housing_relief_type": None, "housing_relief_amt": 0,
             "housed": 0, "company_rent": 0, "employee_rent": 0, "payment_type": "Bank", "overdrawn_bfwd": 0}
        if self.nonresident:      # works abroad: no Kenyan statutory deductions
            f.update(pays_paye=0, pays_nssf=0, pays_nhif=0, pays_housing_levy=0, gets_mpr=0)
        if self.paye_exempt:      # e.g. a disability exemption certificate
            f.update(pays_paye=0)
        if self.pension:
            f.update(pensionable=1, pension_code=self.pension)
        if self.insurance:
            f.update(insurance_relief=1, annual_premiums=self.insurance)
        if self.ooi:
            f.update(housing_relief_type="OOI", housing_relief_amt=self.ooi)
        if self.housed:
            f.update(housed=1, company_rent=self.housed, employee_rent=round(self.housed * 0.3, -2))
        if self.basic < 13_000 and not self.usd:
            f.update(payment_type=self.r.choice(["Cash", "Bank"]))
        return f

    def constants(self, ratio: float = 1.0) -> list[tuple]:
        """(ed_no, amount, units, balance) for the constant entries; ratio pro-rates a first month."""
        out = [(1, round(self.basic * ratio, 2), 0, 0)]
        for ed, amt in ((2, self.house), (75, self.transport), (49, self.airtime), (47, self.car_allowance), (56, self.bike)):
            if amt:
                out.append((ed, round(amt * ratio, 2), 0, 0))
        if self.loan:
            principal = self.loan[0]
            # 15: interest-free, not taxed; 24: interest-free, taxed as a low-interest benefit; 25: 3% interest
            ed = self.r.choice([15, 24, 25])
            out.append((ed, round(principal / self.r.choice([12, 18, 24, 36]), -2), 0, principal))
        if self.helb:
            out.append((18, self.helb, 0, self.helb * self.r.randint(10, 40)))
        return out

    def variables(self, y: int, m: int, months_in: int) -> list[tuple]:
        """Non-constant entries for one month."""
        r = random.Random(f"{self.emp_no}:{y}-{m}")
        out = []
        if self.technical and r.random() < 0.55:
            out.append((3, 0, r.randint(4, 36), 0))                       # overtime hours at 1.5
            if m in (4, 12) and r.random() < 0.5:
                out.append((4, 0, r.randint(8, 16), 0))                   # public-holiday overtime at 2.0
        if self.sales and r.random() < 0.7:
            out.append((22, round(r.uniform(2_000, 120_000), -2) if not self.usd else round(r.uniform(100, 1500)), 0, 0))
        if self.sacco:
            out.append((45, self.sacco, 0, 0))
        if r.random() < 0.06:
            out.append((7, round(self.basic * r.choice([0.2, 0.3, 0.5]), -2), 0, 0))   # mid-month advance
        if r.random() < 0.03:
            out.append((53, round(self.basic / 30 * r.randint(1, 5), 2), 0, 0))       # absence
        if r.random() < 0.02:
            out.append((27, r.choice([4, 10, 20]) if self.usd else r.choice([500, 1_200, 2_500]), 0, 0))  # telephone recoveries
        if m == 12 and months_in >= 6 and r.random() < 0.6:
            out.append((40, round(self.basic * r.choice([0.5, 1.0, 1.0, 1.5]), 2), 0, 0))  # bonus
        if (y, m) == (2026, 2) and r.random() < 0.5:
            out.append((58, round(self.basic * 0.07, 2), 0, 0))           # January increment paid late
        if self.housed:
            out.append((54, round(self.housed * 0.3, -2), 0, 0))
        return out


# Pay items the test data uses: (ed_no, description, category, input type, taxable, constant, ratio)
ED_TYPES = [
    (1, "Basic Pay", "E", "K", 1, 1, 0), (2, "House Allowance", "E", "K", 1, 1, 0),
    (3, "Overtime @1.5", "E", "H", 1, 0, 1.5), (4, "Overtime @2.0", "E", "H", 1, 0, 2.0),
    (7, "Mid Month Advance", "D", "K", 0, 0, 0), (15, "Company Loan", "L", "K", 0, 1, 0),
    (18, "HELB", "L", "K", 0, 1, 0), (20, "Notice Pay", "E", "K", 1, 0, 0), (22, "Commissions", "E", "K", 1, 0, 0),
    (24, "Company Loan 2 (taxed benefit)", "L", "K", 1, 1, 0), (25, "Company Loan 3 (3% interest)", "L", "K", 1, 1, 3),
    (26, "I.O.U", "D", "K", 0, 0, 0), (27, "Telephone Recoveries", "D", "K", 0, 0, 0), (31, "Leave Pay", "E", "K", 1, 0, 0),
    (40, "Bonus", "E", "K", 1, 0, 0), (45, "Sacco Deduction", "D", "K", 0, 0, 0), (47, "Car Allowance", "E", "K", 0, 1, 0),
    (49, "Airtime Allowance", "E", "K", 0, 1, 0), (53, "absence amount", "D", "K", 0, 0, 0),
    (54, "staff house rent", "D", "K", 0, 0, 0), (56, "Bike Allowance", "E", "K", 1, 1, 0),
    (58, "Salary Arrears", "E", "K", 1, 0, 0), (75, "Transport Allowance", "E", "K", 1, 1, 0),
]


def _ensure_setup(conn):
    """Add any pay item, benefit or pension scheme the test data needs and the company lacks."""
    for ed in ED_TYPES:
        conn.execute("INSERT OR IGNORE INTO ed_types (ed_no, description, category, input_type, taxable, constant, ratio) "
                     "VALUES (?,?,?,?,?,?,?)", ed)
    # Test loan types: an interest-free loan taxed as a fringe benefit, and a 3% loan
    conn.execute("UPDATE ed_types SET category = 'L', taxable = 1, constant = 1, ratio = 0, "
                 "description = 'Company Loan 2 (taxed benefit)' WHERE ed_no = 24")
    conn.execute("UPDATE ed_types SET category = 'L', taxable = 1, constant = 1, ratio = 3, "
                 "description = 'Company Loan 3 (3% interest)' WHERE ed_no = 25")
    for b in (("01", "Car"), ("06", "Telephone Benefit")):
        conn.execute("INSERT OR IGNORE INTO benefit_types (code, description) VALUES (?,?)", b)
    for ps in (("01", "PENSION MANAGEMENT", 50, 25, 30000, 10000), ("02", "Personal Pension", 100, 0, 400000, 0)):
        conn.execute("INSERT OR IGNORE INTO pension_schemes (code, description, emp_rate, company_rate, max_employee, "
                     "max_company) VALUES (?,?,?,?,?,?)", ps)


def _set_rates(conn, y, m):
    t1, t2 = nssf_limits(y, m)
    usd = round(129.2 + random.Random(f"usd:{y}-{m}").uniform(-1.2, 1.2), 4)
    conn.execute("UPDATE settings SET nssf_rate = 6, nssf_tier1_limit = ?, nssf_tier2_limit = ?, shif_rate = 2.75, "
                 "shif_min = 300, housing_levy_rate = 1.5, round_down = 0, mpr = 2400, usd_rate = ? WHERE id = 1",
                 (t1, t2, usd))


def build(companies: list[dict], target: Path, log=print) -> dict:
    """Copy each company's database into target and fill it with test pay for 2025 and 2026."""
    from flask import session
    from . import create_app, service

    target = Path(target)
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    reg = []
    for c in companies:
        shutil.copy2(c["path"], target / c["db"])
        reg.append({"code": c["code"], "name": c["name"], "db": c["db"]})
    (target / "companies.json").write_text(json.dumps(reg, indent=2), encoding="utf-8")

    app = create_app({"COMPANY_DIR": str(target)})
    summary = {}
    for c in app.config["COMPANIES"]:
        with app.test_request_context():
            session["company"] = c["code"]
            session["user_name"] = "test data"
            summary[c["code"]] = _fill_company(c, log)
    return summary


def _fill_company(c: dict, log) -> dict:
    from . import service
    conn = dbmod.get_db()
    s = dbmod.settings()
    have_real = conn.execute("SELECT COUNT(*) FROM payroll_results").fetchone()[0] > 0
    # A company with real payroll history keeps it and continues from its current month;
    # the others start in January 2025.
    start = (s["year"], s["month"]) if have_real else START
    if not have_real:
        for t in ("transactions", "transactions_archive", "monthly_benefits", "payroll_results", "payslip_lines", "gratuity"):
            conn.execute(f"DELETE FROM {t}")
        conn.execute("UPDATE settings SET year = ?, month = ? WHERE id = 1", START)
    _ensure_setup(conn)
    conn.commit()

    emps = [dict(r) for r in conn.execute("SELECT * FROM employees")]
    real_pay = {r[0] for r in conn.execute("SELECT DISTINCT emp_no FROM transactions")}
    rnd = random.Random(f"company:{c['code']}")
    profiles, joins, leaves = {}, {}, {}
    month_start = date(*start, 1)
    for e in emps:
        joined = _d(e.get("employment_date")) or date(2020, 1, 1)
        left = _d(e.get("termination_date"))
        if e["terminated"] and not left:
            # inactive in HR with no date: they left at some point in the test period
            left = date(rnd.randint(2025, 2026), rnd.randint(1, 12), 28)
        if left and left < month_start:
            conn.execute("UPDATE employees SET terminated = 1, on_payroll = 0 WHERE emp_no = ?", (e["emp_no"],))
            continue
        if joined > date(*END, 28):
            conn.execute("UPDATE employees SET on_payroll = 0, terminated = 0 WHERE emp_no = ?", (e["emp_no"],))
            continue
        p = Profile(e, c["code"])
        if e["emp_no"] in real_pay:
            p = None                               # real pay entries: leave them as they are
        profiles[e["emp_no"]] = p
        joins[e["emp_no"]] = joined
        leaves[e["emp_no"]] = left

    # Staff abroad are paid in dollars and taxed like other staff, as in the real payroll;
    # one of them per company is a non-resident with no Kenyan statutory deductions
    abroad = sorted(k for k, p in profiles.items() if p and p.abroad)
    if abroad:
        profiles[rnd.choice(abroad)].nonresident = True

    # One P.A.Y.E.-exempt employee and one with deductions bigger than pay, per company
    made = sorted(k for k, p in profiles.items() if p and not p.usd)
    overdrawn = rnd.choice(made) if made else None
    if len(made) >= 10:
        profiles[rnd.choice(made)].paye_exempt = True
        # A few casual workers paid below the NSSF Tier I limit and the SHIF minimum
        for k in rnd.sample(made, max(2, len(made) // 50)):
            p = profiles[k]
            p.basic = round(rnd.uniform(5_500, 9_500), -2)
            p.house = p.transport = p.airtime = p.car_allowance = p.bike = p.car_benefit = p.phone_benefit = 0
            p.loan, p.helb, p.pension, p.insurance, p.ooi, p.housed = None, 0, None, 0, 0, 0
            p.sales = p.technical = False

    for emp_no, p in profiles.items():
        if p:
            f = p.employee_fields()
            conn.execute(f"UPDATE employees SET {', '.join(f'{k} = ?' for k in f)}, terminated = 0 WHERE emp_no = ?",
                         [*f.values(), emp_no])
        conn.execute("UPDATE employees SET on_payroll = 0 WHERE emp_no = ? AND ? > ?",
                     (emp_no, joins[emp_no].isoformat(), month_start.isoformat()))
        if joins[emp_no] <= month_start:
            conn.execute("UPDATE employees SET on_payroll = 1, terminated = 0 WHERE emp_no = ?", (emp_no,))
    conn.commit()

    started = set()
    months = 0
    for y, m in _months():
        if (y, m) < start:
            continue
        period = f"{y}-{m:02d}"
        first, last = date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
        _set_rates(conn, y, m)
        for emp_no, p in profiles.items():
            joined, left = joins[emp_no], leaves[emp_no]
            if joined > last or (left and left < first):
                continue
            if p is None:
                started.add(emp_no)
                continue
            if emp_no not in started:
                started.add(emp_no)
                conn.execute("UPDATE employees SET on_payroll = 1, terminated = 0 WHERE emp_no = ?", (emp_no,))
                ratio = 1.0
                if joined >= first:                    # joined this month: pro-rated first salary
                    ratio = round((last.day - joined.day + 1) / last.day, 4)
                if not conn.execute("SELECT 1 FROM transactions WHERE emp_no = ? AND period = ? AND constant = 1",
                                    (emp_no, period)).fetchone():
                    for ed, amt, units, bal in p.constants(ratio):
                        conn.execute("INSERT INTO transactions (emp_no, period, ed_no, amount, units, balance, constant) "
                                     "VALUES (?,?,?,?,?,?,1)", (emp_no, period, ed, amt, units, bal))
                if ratio < 1:
                    p.full_from = (y, m)
            elif getattr(p, "full_from", None) and p.full_from < (y, m):
                # second month: back to the full salary
                for ed, amt, _u, _b in p.constants(1.0):
                    if ed in (1, 2, 75, 49, 47, 56):
                        conn.execute("UPDATE transactions SET amount = ? WHERE emp_no = ? AND period = ? AND ed_no = ?",
                                     (amt, emp_no, period, ed))
                p.full_from = None
            if (y, m) == (2026, 1):                     # annual increment, 4 to 10 per cent
                rise = 1 + random.Random(f"rise:{emp_no}").choice([0.04, 0.05, 0.07, 0.08, 0.10])
                p.basic = round(p.basic * rise, -1 if p.usd else 0)
                conn.execute("UPDATE transactions SET amount = ? WHERE emp_no = ? AND period = ? AND ed_no = 1",
                             (p.basic, emp_no, period))
            months_in = (y - joined.year) * 12 + m - joined.month
            for ed, amt, units, bal in p.variables(y, m, months_in):
                conn.execute("INSERT INTO transactions (emp_no, period, ed_no, amount, units, balance, constant) "
                             "VALUES (?,?,?,?,?,?,0)", (emp_no, period, ed, amt, units, bal))
            if p.car_benefit:
                conn.execute("INSERT INTO monthly_benefits (emp_no, period, code, amount) VALUES (?,?,?,?)",
                             (emp_no, period, "01", p.car_benefit))
            if p.phone_benefit:
                conn.execute("INSERT INTO monthly_benefits (emp_no, period, code, amount) VALUES (?,?,?,?)",
                             (emp_no, period, "06", p.phone_benefit))
            if emp_no == overdrawn and m in (3, 9):
                conn.execute("INSERT INTO transactions (emp_no, period, ed_no, amount, units, balance, constant) "
                             "VALUES (?,?,26,?,0,0,0)", (emp_no, period, round(p.basic * 1.4, 2)))   # I.O.U bigger than pay
            if left and first <= left <= last:          # last month: notice and leave pay
                conn.execute("INSERT INTO transactions (emp_no, period, ed_no, amount, units, balance, constant) "
                             "VALUES (?,?,31,?,0,0,0)", (emp_no, period, round(p.basic / 30 * p.r.randint(3, 21), 2)))
                if p.r.random() < 0.5:
                    conn.execute("INSERT INTO transactions (emp_no, period, ed_no, amount, units, balance, constant) "
                                 "VALUES (?,?,20,?,0,0,0)", (emp_no, period, p.basic))
        conn.commit()

        n = service.run_payroll()
        # people leaving this month stop after this payroll
        for emp_no, left in leaves.items():
            if left and first <= left <= last:
                conn.execute("UPDATE employees SET terminated = 1, termination_date = ? WHERE emp_no = ?",
                             (left.isoformat(), emp_no))
        conn.commit()
        months += 1
        if (y, m) == END:
            log(f"  {c['code']} {period}: {n} payslips (left open as the current month)")
            break
        if n:
            service.close_month()
        else:                                           # nobody on the payroll yet: just move on a month
            ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
            conn.execute("UPDATE settings SET year = ?, month = ? WHERE id = 1", (ny, nm))
            conn.commit()
        conn = dbmod.get_db()
        if m in (6, 12):
            log(f"  {c['code']} {period}: {n} payslips")

    tot = conn.execute("SELECT COUNT(*), COUNT(DISTINCT period), ROUND(SUM(gross), 2), ROUND(SUM(paye), 2) "
                       "FROM payroll_results WHERE period >= '2025-01'").fetchone()
    return {"months": months, "payslips": tot[0], "periods": tot[1], "gross": tot[2], "paye": tot[3]}
