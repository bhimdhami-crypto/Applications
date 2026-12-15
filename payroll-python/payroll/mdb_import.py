"""Read the original Payroll Plus Access database (Payroll.mdb) into the new schema.

Two ways to read an .mdb file are supported:
  * Windows: pyodbc with the "Microsoft Access Driver (*.mdb, *.accdb)" (pip install pyodbc)
  * Linux / macOS: the mdbtools command-line programs (mdb-export)

The result is a plain dict {table_name: [row dicts]} in the new schema, which
db.load_seed() writes into SQLite.
"""
from __future__ import annotations

import csv
import io
import shutil
import subprocess
from datetime import date, datetime
from werkzeug.security import generate_password_hash


# ---------------------------------------------------------------- readers
def _read_with_mdbtools(path: str) -> dict[str, list[dict]]:
    tables = subprocess.run(["mdb-tables", "-1", path], capture_output=True, text=True, check=True)
    out = {}
    for name in [t for t in tables.stdout.splitlines() if t.strip()]:
        res = subprocess.run(["mdb-export", "-D", "%Y-%m-%d", "-T", "%Y-%m-%d %H:%M:%S", path, name],
                             capture_output=True, text=True, check=True)
        out[name] = list(csv.DictReader(io.StringIO(res.stdout)))
    return out


def _read_with_pyodbc(path: str) -> dict[str, list[dict]]:
    import pyodbc  # type: ignore

    conn = pyodbc.connect(r"DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=" + path)
    cur = conn.cursor()
    names = [r.table_name for r in cur.tables(tableType="TABLE")]
    out = {}
    for name in names:
        cur.execute(f"SELECT * FROM [{name}]")
        cols = [c[0] for c in cur.description]
        out[name] = [dict(zip(cols, row)) for row in cur.fetchall()]
    conn.close()
    return out


def read_mdb(path: str) -> dict[str, list[dict]]:
    if shutil.which("mdb-export"):
        return _read_with_mdbtools(path)
    try:
        return _read_with_pyodbc(path)
    except ImportError as exc:
        raise SystemExit(
            "Cannot read .mdb files: install mdbtools (Linux/macOS) or run "
            "'pip install pyodbc' on Windows with the Microsoft Access Database Engine."
        ) from exc


# ---------------------------------------------------------------- helpers
def _s(v):
    if v is None:
        return None
    v = str(v).strip()
    return v or None


def _f(v, default=0.0):
    if v in (None, ""):
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _b(v):
    return 1 if str(v).strip().lower() in ("1", "-1", "true", "yes", "y") else 0


def _d(v):
    """Dates come as datetime (pyodbc) or 'YYYY-MM-DD' (mdbtools). Blank or year-0 dates -> None."""
    if v in (None, ""):
        return None
    if isinstance(v, (datetime, date)):
        return None if v.year < 1901 or v.year >= 9999 else v.strftime("%Y-%m-%d")
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%m/%d/%y %H:%M:%S", "%m/%d/%Y %H:%M:%S", "%m/%d/%y", "%m/%d/%Y"):
        try:
            d = datetime.strptime(s, fmt)
            break
        except ValueError:
            continue
    else:
        return None
    return None if d.year < 1901 or d.year >= 9999 else d.strftime("%Y-%m-%d")


def _period(month, year, current_month):
    """The original keeps only a two-digit month. Months after the current one belong to last year."""
    m = int(_f(month, current_month))
    return f"{year if m <= current_month else year - 1}-{m:02d}"


# ---------------------------------------------------------------- mapping
def convert(src: dict[str, list[dict]]) -> dict[str, list[dict]]:
    t = lambda name: src.get(name, [])  # noqa: E731
    mc = (t("Monthly Constants") or [{}])[0]
    year = int(_f(mc.get("Year"), date.today().year))
    month = int(_f(mc.get("Month"), 1))
    cd = (t("Company Details") or [{}])[0]

    out: dict[str, list[dict]] = {}
    out["company"] = [{
        "id": 1, "name": _s(cd.get("Name")) or "My Company", "address": _s(cd.get("Address")),
        "email": _s(cd.get("Email")), "telephone": _s(cd.get("Telephone")), "mobile": _s(cd.get("Mobile")),
        "fax": _s(cd.get("FaxNo")), "business": _s(cd.get("Business")),
        "pin": _s(mc.get("PIN")), "nssf_no": _s(mc.get("NSSFNo")), "nhif_no": _s(mc.get("NHIFNo")),
    }]
    out["settings"] = [{
        "id": 1, "year": year, "month": month,
        "nssf_rate": _f(mc.get("NSSFRate"), 5), "max_nssf": _f(mc.get("MaxNSSF"), 200),
        "pension_perc": _f(mc.get("PensionPerc"), 30), "max_pension": _f(mc.get("MaxPension"), 20000),
        "std_loan_int": _f(mc.get("StdLoanInt"), 8), "monthly_hrs": _f(mc.get("MonthlyHrs"), 195),
        "daily_casual_hrs": _f(mc.get("DailyCasualHrs"), 8), "mpr": _f(mc.get("MPR"), 1162),
        "max_hosp": _f(mc.get("MaxHOSP"), 4000), "max_ooi": _f(mc.get("MaxOOI"), 8333),
        "insurance_rate": _f(mc.get("InsuranceRate"), 15), "max_insurance": _f(mc.get("MaxInsurance"), 3000),
        "paye_gl": _s(mc.get("PAYEGL")), "nssf_gl": _s(mc.get("NSSFGL")), "nhif_gl": _s(mc.get("NHIFGL")),
        "pension_gl": _s(mc.get("PENGL")), "net_gl": _s(mc.get("NETGL")), "gross_gl": _s(mc.get("GrossGL")),
        "house_gl": _s(mc.get("HouseGL")), "overdrawn_gl": _s(mc.get("OdCFWDGL")),
        # The old program's rules: flat NSSF, NHIF bands, no levy, whole shillings.
        # Load today's rates from Setup > Monthly constants when you are ready.
        "nssf_tier1_limit": 0, "nssf_tier2_limit": 0, "shif_rate": 0, "shif_min": 0,
        "housing_levy_rate": 0, "round_down": 1,
    }]
    # Later releases of the program (2024 onwards) hold NSSF tier limits and a SHIF switch;
    # their SHIF and Housing Levy rates were fixed in the program at 2.75% (minimum 300) and 1.5%.
    st = out["settings"][0]
    if _f(mc.get("upperNSSF")) > 0:
        st.update(nssf_tier1_limit=_f(mc.get("lowerNSSF")), nssf_tier2_limit=_f(mc.get("upperNSSF")),
                  nssf_rate=6.0, max_nssf=_f(mc.get("upperNSSF")) * 0.06, round_down=0)
    if _f(mc.get("USD")) > 0:
        st["usd_rate"] = _f(mc.get("USD"))
    if _b(mc.get("DeductSHIF")):
        st.update(shif_rate=2.75, shif_min=300.0, housing_levy_rate=1.5, round_down=0)
    out["paye_rates"] = [{"band_from": _f(r.get("FROM")), "band_to": _f(r.get("TO")), "rate": _f(r.get("RATE"))}
                         for r in t("PAYE Rates")]
    out["paye_rates_history"] = [
        {"years_back": n, "band_from": _f(r.get("FROMKSH")), "band_to": _f(r.get("TOKSH")), "rate": _f(r.get("RATE"))}
        for n in range(1, 6) for r in t(f"PAYE Rates Yr{n}")]
    mpr = (t("MPR Records") or [{}])[0]
    out["mpr_history"] = [{"years_back": n, "rate": _f(mpr.get(f"RateYear{n}"), 0)} for n in range(1, 6)]
    out["nhif_rates"] = [{"band_from": _f(r.get("FROM")), "band_to": _f(r.get("TO")), "amount": _f(r.get("RATE"))}
                         for r in t("NHIF Rates")]

    simple = lambda rows: [{"code": _s(r.get("Code")), "description": _s(r.get("Description")) or ""}  # noqa: E731
                           for r in rows if _s(r.get("Code"))]
    out["departments"] = simple(t("Departments"))
    out["districts"] = simple(t("Districts"))
    out["ethnic_groups"] = simple(t("Tribes"))
    out["security_categories"] = simple(t("Security Categories"))
    out["sections"] = [dict(code=_s(r["Code"]), description=_s(r.get("Description")) or "",
                            department=_s(r.get("Department"))) for r in t("Sections") if _s(r.get("Code"))]
    out["subsections"] = [dict(code=_s(r["Code"]), description=_s(r.get("Description")) or "",
                               section=_s(r.get("Section"))) for r in t("Subsections") if _s(r.get("Code"))]
    out["positions"] = [dict(code=_s(r["Code"]), description=_s(r.get("Description")) or "",
                             reports_to=_s(r.get("ReportsTo"))) for r in t("Positions") if _s(r.get("Code"))]
    out["grades"] = [dict(code=_s(r["Code"]), description=_s(r.get("Description")) or "",
                          lower_basic=_f(r.get("LowerBasic")), upper_basic=_f(r.get("UpperBasic")))
                     for r in t("Employee Grades") if _s(r.get("Code"))]
    out["leave_types"] = [dict(code=_s(r["Code"]), description=_s(r.get("Description")) or "",
                               days=_f(r.get("Days"), 21), saturday=_b(r.get("Saturday")),
                               sunday=_b(r.get("Sunday")), holiday=_b(r.get("Holiday")))
                          for r in t("Leave Setup") if _s(r.get("Code"))]
    out["ed_types"] = [dict(ed_no=int(_f(r["EDNo"])), description=_s(r.get("Description")) or "",
                            category=(_s(r.get("Category")) or "E").upper(),
                            input_type=(_s(r.get("EDType")) or "K").upper(),
                            taxable=_b(r.get("Taxable")), constant=_b(r.get("Constant")),
                            ratio=_f(r.get("Ratio")), gl_code=_s(r.get("GLCode")),
                            no_levy=_b(r.get("NoHousingLevy")), no_shif=_b(r.get("NoSHA")))
                       for r in t("ED Setup") if _s(r.get("EDNo"))]
    out["benefit_types"] = [dict(code=_s(r["Code"]), description=_s(r.get("Description")) or "",
                                 default_amount=_f(r.get("Rate")), gl_code=_s(r.get("GLAccount")),
                                 carry_forward=_b(r.get("CFWDCommRate")))
                            for r in t("Benefits Setup") if _s(r.get("Code"))]
    out["pension_schemes"] = [dict(code=_s(r["Code"]), description=_s(r.get("Description")) or "",
                                   emp_rate=_f(r.get("EmpRate")), company_rate=_f(r.get("CompanyRate")),
                                   max_employee=_f(r.get("MaxEmployee")), max_company=_f(r.get("MaxCompany")),
                                   basis=_s(r.get("Basis")) or "Basic Pay")
                              for r in t("Pension Setup") if _s(r.get("Code"))]
    seen = set()
    out["bank_codes"] = []
    for r in t("Bank Codes"):
        ref = _s(r.get("BankRef"))
        if ref and ref not in seen:
            seen.add(ref)
            out["bank_codes"].append(dict(bank_ref=ref, name=_s(r.get("Name")) or "", branch=_s(r.get("Branch")),
                                          address=_s(r.get("Address")), sfi_code=_s(r.get("SFICode"))))

    pay_types = {"1": "Bank", "2": "Cash", "3": "Cheque"}
    out["employees"] = []
    for r in t("Employee File"):
        if not _s(r.get("EmpNo")):
            continue
        hrt = (_s(r.get("HousingReliefType")) or "").upper()
        term_date = _d(r.get("TerminationDate"))
        out["employees"].append(dict(
            emp_no=_s(r["EmpNo"]), first_name=_s(r.get("FirstName")) or "", middle_name=_s(r.get("MiddleName")),
            surname=_s(r.get("SurName")) or "", sex=_s(r.get("Sex")), marital_status=_s(r.get("MaritalStatus")),
            date_of_birth=_d(r.get("DateofBirth")), nationality=_s(r.get("Nationality")), id_no=_s(r.get("IDNo")),
            passport_no=_s(r.get("PassportNo")), ethnic_group=_s(r.get("Tribe")), district=_s(r.get("District")),
            spouse=_s(r.get("Spouse")), next_of_kin=_s(r.get("NKin")), telephone=_s(r.get("Telephone")),
            mobile=_s(r.get("MobileNo")), postal_address=_s(r.get("Address")), home_address=_s(r.get("HomeAddress")),
            department=_s(r.get("Department")), section=_s(r.get("Section")), subsection=_s(r.get("Subsection")),
            position=_s(r.get("Position")), grade=_s(r.get("Grade")), category=_s(r.get("Category")) or "Permanent",
            leave_code=_s(r.get("LeaveCode")), gl_code=_s(r.get("GLCode")), employment_date=_d(r.get("EmploymentDate")),
            terminated=_b(r.get("Terminated")), termination_date=term_date if _b(r.get("Terminated")) else None,
            pin_no=_s(r.get("PINNo")), nssf_no=_s(r.get("NSSFNo")), nhif_no=_s(r.get("NHIFNo")),
            pension_no=_s(r.get("PensionNo")),
            # Later releases keep the pay currency in the OffDay column ("USD" or blank).
            currency="USD" if (_s(r.get("OffDay")) or "").upper() == "USD" else "KES",
            payment_type=pay_types.get(_s(r.get("PaymentType")) or "", _s(r.get("PaymentType")) or "Bank"),
            bank_ref=_s(r.get("BankRef")), bank_account=_s(r.get("BankAccount")),
            pays_paye=_b(r.get("PAYE")), pays_nssf=_b(r.get("NSSF")), pays_nhif=_b(r.get("NHIF")),
            gets_mpr=_b(r.get("MPR")), pensionable=_b(r.get("Pensionable")), pension_code=_s(r.get("PensionCode")),
            insurance_relief=_b(r.get("InsuranceRelief")), annual_premiums=_f(r.get("AnnualPremiums")),
            housing_relief_type=hrt if hrt in ("HOSP", "OOI") else None,
            housing_relief_amt=_f(r.get("HousingReliefAmt")),
            housed=_b(r.get("Housed")), agriculture_emp=_b(r.get("AgricultureEmp")),
            company_rent=_f(r.get("CompanyRent")) if _b(r.get("Housed")) else 0.0,
            employee_rent=_f(r.get("EmployeeRent")),
            monthly_hours=_f(r.get("MonthlyHours")), daily_rate=_f(r.get("DailyRate")),
            overdrawn_bfwd=_f(r.get("OverdrawnBFWD")),
        ))
    emp_nos = {e["emp_no"] for e in out["employees"]}
    ed_nos = {e["ed_no"] for e in out["ed_types"]}

    out["transactions"] = [dict(
        emp_no=_s(r["EmpNo"]), period=f"{year}-{month:02d}", ed_no=int(_f(r["EDCode"])),
        amount=_f(r.get("Amount")), units=_f(r.get("Rate")), balance=_f(r.get("Balance")),
        constant=_b(r.get("Constant")))
        for r in t("Transaction Entries")
        if _s(r.get("EmpNo")) in emp_nos and int(_f(r.get("EDCode"))) in ed_nos]
    out["transactions_archive"] = [dict(
        emp_no=_s(r["EmpNo"]), period=_period(r.get("Month"), year, month), ed_no=int(_f(r["EDCode"])),
        amount=_f(r.get("Amount")), units=_f(r.get("Rate")), balance=_f(r.get("Balance")),
        interest=_f(r.get("Interest")), computed=_f(r.get("Amount")), constant=_b(r.get("Constant")))
        for r in t("Transaction Entries Archive") if _s(r.get("EmpNo")) in emp_nos]
    ben_codes = {b["code"] for b in out["benefit_types"]}
    out["monthly_benefits"] = [dict(emp_no=_s(r["EmpNo"]), period=f"{year}-{month:02d}", code=_s(r["Code"]),
                                    amount=_f(r.get("Rate")))
                               for r in t("Monthly Benefits")
                               if _s(r.get("EmpNo")) in emp_nos and _s(r.get("Code")) in ben_codes]

    # Closed months of history -> payroll_results, so P9A and P10 work for imported data.
    out["payroll_results"] = []
    for r in t("Tax Details"):
        if _s(r.get("EmpNo")) not in emp_nos:
            continue
        gross, nssf, paye = _f(r.get("Gross")), _f(r.get("NSSF")), _f(r.get("TaxDeducted"))
        nhif, pension = _f(r.get("NHIF")), _f(r.get("PENSION"))
        out["payroll_results"].append(dict(
            period=_period(r.get("Month"), year, month), emp_no=_s(r["EmpNo"]),
            basic=_f(r.get("BASIC")), house_allowance=_f(r.get("HALLOW")), gross=gross, taxable_earnings=gross,
            benefits=_f(r.get("Benefit")), loan_benefit=0.0, housing=_f(r.get("Housing")),
            nssf=nssf, pension=pension, company_pension=_f(r.get("CPENSION")),
            pension_relief=_f(r.get("ActualPension")), housing_relief=_f(r.get("OOI")),
            taxable=_f(r.get("Rounded")), tax_charged=_f(r.get("TaxCharged")), mpr=_f(r.get("MPR")),
            insurance_relief=_f(r.get("LIFE_REL")), paye=paye, nhif=nhif,
            other_deductions=0.0, total_deductions=round(gross - _f(r.get("NETT")), 2), net_pay=_f(r.get("NETT")),
            overdrawn_cfwd=_f(r.get("OverdrawnCFWD")), hours=_f(r.get("HOURS")),
            closed=1 if (_s(r.get("CLOSED")) or "").upper() == "Y" else 0))
    # The current month is re-run in the new app, so drop imported rows for it.
    cur = f"{year}-{month:02d}"
    out["payroll_results"] = [p for p in out["payroll_results"] if p["period"] != cur]

    out["tax_payments"] = [dict(period=_period(r.get("Month"), year, month), paid_on=_d(r.get("Date")),
                                cheque_no=_s(r.get("ChequeNo")), bank=_s(r.get("Bank")))
                           for r in t("Monthly Tax Payment") if _s(r.get("Month"))]

    # Users: the original stored plain-text passwords; hash them here.
    out["users"] = [dict(code=_s(r["Code"]), name=_s(r.get("Name")) or _s(r["Code"]),
                         password_hash=generate_password_hash(str(r.get("Password") or "")),
                         category=_s(r.get("SecurityCategory")) or "01")
                    for r in t("Users") if _s(r.get("Code"))]
    perm_map = {
        "CompanyDetails": "company", "CompanyStructure": "structure", "Positions": "structure",
        "Grades": "structure", "Districts": "structure", "EthnicGroups": "structure",
        "Constants": "constants", "MonthlyTaxPayments": "constants", "Banks": "banks",
        "Pensions": "pensions", "Benefits": "benefits", "EDSetup": "ed_setup",
        "EmployeeDetails": "employees", "EmployeePayroll": "employee_payroll",
        "ConstantEntries": "constant_entries", "NonConstantEntries": "nonconstant_entries",
        "BatchEntries": "batch_entries", "BenefitsEntry": "benefits_entry", "DirectBenefitsEntry": "gratuity",
        "ProcessPayroll": "process_payroll", "CloseMonth": "close_month", "SecurityCategories": "security",
        "Users": "security", "Permissions": "security", "SelectReport": "reports",
    }
    perms: dict[tuple, int] = {}
    for r in t("Permissions"):
        cat = _s(r.get("Category"))
        for col, key in perm_map.items():
            perms[(cat, key)] = max(perms.get((cat, key), 0), _b(r.get(col)))
    out["permissions"] = [dict(category=c, permission=p, allowed=a) for (c, p), a in perms.items()]
    return out
