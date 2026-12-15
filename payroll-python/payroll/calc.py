"""Payroll engine: Kenyan PAYE, NSSF, SHIF (or the old NHIF), Housing Levy, pensions, loans, savings and benefits.

Pure functions with no database access, so the rules can be tested on their own.
Rules follow the original Payroll Plus; figures checked against its saved payslips
(see tests/test_calc.py).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

DENOMINATIONS = [1000, 500, 200, 100, 50, 20, 10, 5, 1]


def band_tax(amount: float, bands: list[dict]) -> float:
    """Progressive tax. bands: [{band_from, band_to, rate %}] sorted ascending; band_to is the upper limit."""
    tax, lower = 0.0, 0.0
    for b in sorted(bands, key=lambda b: b["band_to"]):
        upper = b["band_to"]
        if amount > lower:
            tax += (min(amount, upper) - lower) * b["rate"] / 100.0
        lower = upper
    return tax


def band_lookup(amount: float, bands: list[dict], key="amount") -> float:
    """Flat amount for the band the figure falls in (NHIF). Above the top band -> top band amount."""
    if not bands or amount <= 0:
        return 0.0
    ordered = sorted(bands, key=lambda b: b["band_from"])
    for b in ordered:
        if b["band_from"] <= amount <= b["band_to"]:
            return b[key]
    if amount > ordered[-1]["band_to"]:
        return ordered[-1][key]
    # Gaps between bands (e.g. 1499.50): use the band below.
    below = [b for b in ordered if b["band_from"] <= amount]
    return below[-1][key] if below else 0.0


def t2_mode(settings: dict) -> bool:
    return bool(settings.get("nssf_tier2_limit"))


def coinage(net: float) -> dict[int, int]:
    rest = int(math.floor(max(net, 0)))
    out = {}
    for d in DENOMINATIONS:
        out[d], rest = divmod(rest, d)
    return out


@dataclass
class Line:
    section: str            # Earnings | Benefits | Taxation | Deductions | Summary
    description: str
    amount: float
    ed_no: int | None = None
    balance: float | None = None
    gl_code: str | None = None


@dataclass
class Result:
    emp_no: str
    lines: list[Line] = field(default_factory=list)
    totals: dict = field(default_factory=dict)
    archive: list[dict] = field(default_factory=list)   # per-transaction computed amounts and interest


def compute(emp: dict, txs: list[dict], ed_types: dict[int, dict], benefits: list[dict],
            settings: dict, paye_bands: list[dict], nhif_bands: list[dict],
            pension: dict | None = None, gratuity_tax: float = 0.0) -> Result:
    """Compute one employee's payroll for one period.

    emp: employee row; txs: this period's transactions; benefits: [{description, amount, gl_code}].
    """
    s = settings
    r = Result(emp["emp_no"])
    # Staff paid in US dollars: entries are in USD; work everything out in KES at the month's rate.
    currency = (emp.get("currency") or "KES").upper()
    fx = (s.get("usd_rate") or 0) if currency == "USD" else 1.0
    if currency == "USD" and not fx:
        raise ValueError(f"{emp['emp_no']} is paid in USD: set the USD rate in Monthly constants")
    if fx != 1.0:
        txs = [dict(t, amount=t["amount"] * fx, balance=t["balance"] * fx) for t in txs]
    modern = not s.get("round_down", 0)

    def shilling(v):     # nearest shilling, halves to even (Visual Basic's Round, as the original program)
        return float(round(v)) if modern else v
    monthly_hours = emp.get("monthly_hours") or s["monthly_hrs"] or 195
    basic = sum(t["amount"] for t in txs if t["ed_no"] == 1)
    house = sum(t["amount"] for t in txs if t["ed_no"] == 2)
    hourly = basic / monthly_hours if monthly_hours else 0

    gross = taxable_cash = 0.0
    no_levy_amt = no_shif_amt = 0.0   # earnings left out of the levy / SHIF base
    other_ded = 0.0
    loan_benefit = 0.0
    ded_lines: list[Line] = []

    for t in sorted(txs, key=lambda t: t["ed_no"]):
        ed = ed_types[t["ed_no"]]
        cat, kind = ed["category"], ed["input_type"]
        if kind == "H":
            value = round(t["units"] * hourly * (ed["ratio"] or 1), 2)
        elif kind == "R":
            rate = t["units"] or ed["ratio"]
            value = round(basic * rate / 100.0, 2)
        else:
            value = t["amount"]
        interest = 0.0

        if cat in ("E", "M"):
            gross += value
            if ed.get("no_levy"):
                no_levy_amt += value
            if ed.get("no_shif"):
                no_shif_amt += value
            if ed["taxable"] and cat == "E":
                taxable_cash += value
            r.lines.append(Line("Earnings", ed["description"], value, ed["ed_no"], gl_code=ed["gl_code"]))
        elif cat == "D":
            other_ded += value
            ded_lines.append(Line("Deductions", ed["description"], value, ed["ed_no"], gl_code=ed["gl_code"]))
        elif cat == "L":
            bal = t["balance"]
            value = min(value, bal) if bal > 0 else value
            if ed["ratio"] and bal > 0:
                interest = round(bal * ed["ratio"] / 100.0 / 12.0, 2)
            # Loan at less than the prescribed rate: the saving is a taxable benefit.
            if ed["taxable"] and bal > 0 and ed["ratio"] < s["std_loan_int"]:
                loan_benefit += bal * (s["std_loan_int"] - ed["ratio"]) / 100.0 / 12.0
            other_ded += value + interest
            ded_lines.append(Line("Deductions", ed["description"], value, ed["ed_no"],
                                  balance=round(bal - value, 2), gl_code=ed["gl_code"]))
            if interest:
                ded_lines.append(Line("Deductions", f"{ed['description']} interest", interest, ed["ed_no"],
                                      gl_code=ed["gl_code"]))
        elif cat == "S":
            other_ded += value
            ded_lines.append(Line("Deductions", ed["description"], value, ed["ed_no"],
                                  balance=round(t["balance"] + value, 2), gl_code=ed["gl_code"]))
        r.archive.append({"id": t.get("id"), "computed": value, "interest": interest})

    # Non-cash benefits
    ben_total = 0.0
    for b in benefits:
        ben_total += b["amount"]
        r.lines.append(Line("Benefits", b["description"], b["amount"], gl_code=b.get("gl_code")))

    # Housing benefit: higher of 15% of income (10% for agricultural employees) or the rent the
    # company pays, less rent recovered from the employee.
    housing = 0.0
    if emp.get("housed"):
        pct = 0.10 if emp.get("agriculture_emp") else 0.15
        housing = max(pct * (taxable_cash + ben_total), emp.get("company_rent") or 0)
        housing = max(0.0, housing - (emp.get("employee_rent") or 0))

    # NSSF: tiered (NSSF Act 2013: Tier I up to the lower earnings limit, Tier II up to the upper limit),
    # or the old flat rate with a cap when no tier limits are set.
    nssf = nssf_t1 = nssf_t2 = 0.0
    if emp.get("pays_nssf"):
        t1, t2 = s.get("nssf_tier1_limit") or 0, s.get("nssf_tier2_limit") or 0
        rate = s["nssf_rate"] / 100.0
        if t2:
            nssf_t1 = shilling(round(min(gross, t1) * rate, 2))
            nssf_t2 = shilling(round(max(0.0, min(gross, t2) - t1) * rate, 2))
            nssf = round(nssf_t1 + nssf_t2, 2)
        else:
            nssf = nssf_t1 = round(min(gross * rate, s["max_nssf"]), 2)

    # Health insurance: SHIF (% of gross with a minimum) when a SHIF rate is set, else the NHIF band table.
    shif_mode = bool(s.get("shif_rate"))
    health = 0.0
    if emp.get("pays_nhif"):
        if shif_mode:
            base = gross - no_shif_amt
            health = max(base * s["shif_rate"] / 100.0, s.get("shif_min") or 0) if base > 0 else 0.0
            # SHIF is rounded up to the next shilling (as the SHA and the original program do).
            health = float(math.ceil(round(health, 2))) if modern else round(health, 2)
        else:
            health = band_lookup(gross, nhif_bands)
    # Affordable Housing Levy: employee share; the employer pays the same again.
    levy = 0.0
    if s.get("housing_levy_rate") and emp.get("pays_housing_levy", 1):
        levy = round(max(0.0, gross - no_levy_amt) * s["housing_levy_rate"] / 100.0, 4)

    # Pension
    emp_pension = co_pension = 0.0
    if emp.get("pensionable") and pension:
        base = {"Gross Pay": gross, "Basic Pay + House Allowance": basic + house}.get(pension["basis"], basic)
        emp_pension = base * pension["emp_rate"] / 100.0
        if pension["max_employee"]:
            emp_pension = min(emp_pension, pension["max_employee"])
        co_pension = base * pension["company_rate"] / 100.0
        if pension["max_company"]:
            co_pension = min(co_pension, pension["max_company"])
        emp_pension, co_pension = round(emp_pension, 2), round(co_pension, 2)

    pension_relief = nssf + emp_pension
    caps = [s["max_pension"]] if s["max_pension"] else []
    if s["pension_perc"]:
        caps.append(gross * s["pension_perc"] / 100.0)
    if caps and emp_pension:
        pension_relief = min(pension_relief, *caps)

    # Home ownership savings plan / owner-occupier interest
    housing_relief = 0.0
    hrt = (emp.get("housing_relief_type") or "").upper()
    if hrt == "HOSP":
        housing_relief = min(emp.get("housing_relief_amt") or 0, s["max_hosp"])
    elif hrt == "OOI":
        housing_relief = min(emp.get("housing_relief_amt") or 0, s["max_ooi"])

    # Since December 2024 SHIF and the Housing Levy are deducted before PAYE (Tax Laws (Amendment) Act 2024).
    health_relief = health if shif_mode else 0.0
    taxable = taxable_cash + ben_total + loan_benefit + housing - pension_relief - housing_relief - health_relief - levy
    legacy_round = bool(s.get("round_down", 0))
    taxable = float(max(0, math.floor(taxable))) if legacy_round else shilling(max(0.0, taxable))

    tax_charged = mpr = ins_relief = paye = 0.0
    if emp.get("pays_paye"):
        tax_charged = band_tax(taxable, paye_bands)
        tax_charged = float(math.floor(tax_charged)) if legacy_round else round(tax_charged, 2)
        mpr = s["mpr"] if emp.get("gets_mpr") else 0.0
        if emp.get("insurance_relief") and emp.get("annual_premiums"):
            ins_relief = min(emp["annual_premiums"] / 12.0 * s["insurance_rate"] / 100.0, s["max_insurance"])
            ins_relief = round(ins_relief, 2)
        paye = round(max(0.0, tax_charged - mpr - ins_relief), 2)
    nhif = health
    health_label = "S.H.I.F." if shif_mode else "N.H.I.F."

    # Assemble the payslip
    r.lines.append(Line("Taxation", "Gross earnings", gross))
    if nssf:
        r.lines.append(Line("Taxation", "NSSF relief", nssf))
    if health_relief:
        r.lines.append(Line("Taxation", "SHIF relief", health_relief))
    if levy:
        r.lines.append(Line("Taxation", "Housing levy relief", levy))
    if emp_pension:
        r.lines.append(Line("Taxation", "Pension relief", pension_relief - nssf))
    if loan_benefit:
        r.lines.append(Line("Taxation", "Low interest rate benefit", round(loan_benefit, 2)))
    if housing:
        r.lines.append(Line("Taxation", "Housing benefit", round(housing, 2)))
    if housing_relief:
        r.lines.append(Line("Taxation", f"{hrt} relief", housing_relief))
    r.lines.append(Line("Taxation", "Taxable pay", taxable))
    r.lines.append(Line("Taxation", "Tax charged", tax_charged))
    if mpr:
        r.lines.append(Line("Taxation", "Monthly personal relief", mpr))
    if ins_relief:
        r.lines.append(Line("Taxation", "Insurance relief", ins_relief))

    statutory = [Line("Deductions", "P.A.Y.E.", paye, gl_code=s.get("paye_gl")),
                 Line("Deductions", "N.S.S.F.", nssf, gl_code=s.get("nssf_gl")),
                 Line("Deductions", health_label, nhif, gl_code=s.get("nhif_gl"))]
    if levy:
        statutory.append(Line("Deductions", "Housing levy", levy, gl_code=s.get("levy_gl")))
    if emp_pension:
        statutory.append(Line("Deductions", "Pension", emp_pension, gl_code=s.get("pension_gl")))
    if gratuity_tax:
        statutory.append(Line("Deductions", "PAYE on gratuity", gratuity_tax, gl_code=s.get("paye_gl")))
    od_bfwd = emp.get("overdrawn_bfwd") or 0.0
    if od_bfwd:
        statutory.append(Line("Deductions", "Overdrawn b/f", od_bfwd, gl_code=s.get("overdrawn_gl")))
    r.lines.extend(statutory + ded_lines)

    total_ded = round(paye + nssf + nhif + levy + emp_pension + gratuity_tax + od_bfwd + other_ded, 2)
    net = round(gross - total_ded, 2)
    od_cfwd = 0.0
    if net < 0:
        od_cfwd, net = -net, 0.0
        r.lines.append(Line("Summary", "Overdrawn c/f", od_cfwd))
    r.lines.append(Line("Summary", "Total deductions", total_ded))
    r.lines.append(Line("Summary", "Net pay", net, gl_code=s.get("net_gl")))
    net_fx = float(math.floor(net / fx)) if fx != 1.0 else net   # USD net pay in whole dollars
    if fx != 1.0:
        r.lines.append(Line("Summary", f"Net pay in USD at {fx:,.4f}", net_fx))
    if co_pension:
        r.lines.append(Line("Summary", "Company pension contribution", co_pension))
    if nssf and t2_mode(s):
        r.lines.append(Line("Summary", "Employer NSSF contribution", nssf))
    if levy:
        r.lines.append(Line("Summary", "Employer housing levy", levy))

    r.totals = dict(
        basic=basic, house_allowance=house, gross=round(gross, 2), taxable_earnings=round(taxable_cash, 2),
        benefits=round(ben_total, 2), loan_benefit=round(loan_benefit, 4), housing=round(housing, 2),
        nssf=nssf, pension=emp_pension, company_pension=co_pension, pension_relief=round(pension_relief, 2),
        housing_relief=housing_relief, taxable=taxable, tax_charged=tax_charged, mpr=mpr,
        insurance_relief=ins_relief, paye=paye, nhif=nhif, housing_levy=levy, nssf_tier1=nssf_t1,
        nssf_tier2=nssf_t2, currency=currency, fx_rate=fx, net_pay_fx=net_fx, other_deductions=round(other_ded, 2),
        total_deductions=total_ded, net_pay=net, overdrawn_cfwd=od_cfwd, hours=monthly_hours,
    )
    return r


def gratuity_tax(amount: float, years: int, past: list[dict], history_bands: dict[int, list[dict]],
                 history_mpr: dict[int, float]) -> tuple[float, list[dict]]:
    """Tax a lump sum by spreading it over up to five past years.

    past: one dict per year back (1..years): {taxable: annual taxable pay, paye: PAYE paid}.
    Returns (total extra tax, per-year breakdown).
    """
    years = max(1, min(int(years), 5))
    share = amount / years
    detail, total = [], 0.0
    for n in range(1, years + 1):
        p = past[n - 1] if n - 1 < len(past) else {"taxable": 0, "paye": 0}
        annual_bands = [dict(b, band_to=b["band_to"] * 12, band_from=b["band_from"] * 12)
                        for b in history_bands.get(n, [])]
        new_income = (p.get("taxable") or 0) + share
        new_tax = band_tax(new_income, annual_bands) - history_mpr.get(n, 0) * 12
        new_tax = max(0.0, math.floor(new_tax))
        extra = max(0.0, new_tax - (p.get("paye") or 0))
        total += extra
        detail.append(dict(years_back=n, taxable=p.get("taxable") or 0, paye=p.get("paye") or 0,
                           share=round(share, 2), new_tax=new_tax, extra=extra))
    return total, detail
