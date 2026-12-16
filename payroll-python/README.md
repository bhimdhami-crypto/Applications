# MFI Staff Management (Python web portal)

Staff records and payroll for the MFI group's four companies: **MFI Document Solutions Ltd. (DS)**, **MFI Managed Document Solutions Ltd. (MDS)**, **MFI Technology Solutions Ltd. (TS)** and **Coreinfinity Solutions Ltd. (CI)**. It looks and works like the Mindspace HR Portal (white, grey and orange, grouped side menu, light and dark themes).

- **Four companies.** Each company keeps its own database: staff, pay entries, payroll month, payslips and statutory returns. Pick the company when you sign in, or switch with the company menu. One login works in all four; a change to users or permissions is copied to every company.
- **Group companies** page: active, inactive and payroll headcounts, staff by division, and this month's payroll for each company side by side.
- **Staff directory** with search and filters (status, payroll, division, location), and **Import staff details**: upload the HR system's staff export (.xlsx) and each row goes to the company in its Company column. Staff already on a payroll keep their pay details; others are added as HR records that are not on the payroll until you tick "On this company's payroll".

The payroll is a Python rewrite of the **Payroll Plus** desktop payroll (Visual Basic 6 + Microsoft Access + Crystal Reports, 2009) as a web portal that runs on your own computer at **http://127.0.0.1:5000**.

It keeps the original's menus and data model, can load an existing `Payroll.mdb` directly, and works out pay under **current Kenyan rules** (December 2026): P.A.Y.E. bands and the 2,400 personal relief, SHIF, the Affordable Housing Levy and the tiered NSSF, as well as pensions, loans, savings, non-cash benefits and gratuity. The old program's rules (NHIF bands, flat NSSF, whole shillings) are still there for imported data.

Built with Flask and SQLite. No internet connection, database server or Microsoft Office is needed.

## Start it

You need Python 3.10 or newer ([python.org](https://www.python.org/downloads/); on Windows tick "Add Python to PATH").

**Windows:** double-click `start_windows.bat`.
**macOS / Linux:** run `./start.sh`.

The first start creates a `.venv` folder, installs Flask and Waitress, creates the database with demo data and opens your browser. Sign in as **admins / admins**, then change the password under Security → Change password.

Or by hand:

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows   (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
python run.py                     # http://127.0.0.1:5000
```

Options:

| Command | What it does |
|---|---|
| `python run.py --port 8080` | Use another port |
| `python run.py --host 0.0.0.0` | Let other computers on your network open it at `http://<this-pc>:5000` |
| `python run.py --import "C:\Program Files\Payroll Plus\Payroll.mdb" --company TS` | Replace one company's payroll with the data in an original Payroll Plus database |
| `python run.py --import-staff "Staff Details.xlsx"` | Load the HR staff register into all four companies (same as Staff directory → Import staff details) |
| `python run.py --reset --company DS` | Start one company again from the demo data |
| `python run.py --make-test-data` | Build a **test copy** of all four companies with made-up pay for every month of 2025 and 2026 (your real data is only read) |
| `python run.py --test-data` (or `start_test_data_windows.bat`) | Open the test copy on **http://127.0.0.1:5001**, marked TEST DATA |
| `python run.py --create-admin` (or `create_admin_windows.bat`) | Add an administrator login, or reset one's password; you type the password |

### Test data for 2025 and 2026

`--make-test-data` copies the four company databases to `instance/test-data/` and fills every month from January 2025 to December 2026 with invented pay for the real staff list (joining and leaving dates included). The pay is spread to hit every case: each P.A.Y.E. band from nil to 35%, casual pay below the NSSF Tier I limit and the SHIF minimum, USD and non-resident staff, a P.A.Y.E.-exempt employee, overtime at 1.5 and 2.0, commissions, allowances, loans (interest-free, taxed as a benefit, and at 3%), HELB, Sacco, advances, absence, deductions bigger than pay, pensions up to the cap, insurance relief, owner-occupier interest, company housing, car and phone benefits, mid-month joiners, leavers with notice and leave pay, December bonuses, January 2026 increments with February arrears, and the NSSF tier changes of February 2025 and February 2026. December 2026 is left open as the current month. A company with real payroll history (TS) keeps it and continues from its current month. Run `start_test_data_windows.bat rebuild` to make it again from the latest real data.

The databases are in `instance/companies/` (`DS.sqlite`, `MDS.sqlite`, `TS.sqlite`, `CI.sqlite`, and `companies.json` with the company names). Back them up by copying that folder. An install from before companies existed kept everything in `instance/payroll.sqlite`; on the first start that file becomes the TS company. Setting `PAYROLL_DB` runs a single company from that file instead.

### Using your own data instead of the demo

Run `python run.py --import "path\to\Payroll.mdb"` once (or `start_windows.bat --import "path\to\Payroll.mdb"`). It replaces the demo database with your data; from then on just start the portal as usual. A database built elsewhere can also be copied in as `instance/payroll.sqlite`. Keep real payroll data out of git: `instance/` is ignored.

### Importing an existing Payroll.mdb

* **Windows:** `pip install pyodbc`. The Microsoft Access Database Engine must be installed (it comes with Office; otherwise install the free *Microsoft Access Database Engine 2016 Redistributable* matching your Python's 32/64-bit).
* **macOS / Linux:** install `mdbtools` (`brew install mdbtools` or `apt install mdbtools`).

The import reads both the 2009 release and the later release with SHIF, Housing Levy, NSSF tiers and USD pay (its NSSF limits, SHIF switch and USD rate come across). It brings over company details, monthly constants, P.A.Y.E./N.H.I.F. tables and the five past years' rates, the whole company structure, ED setup, benefits, pension schemes, bank codes, employees, the current month's entries, archived entries, past months' tax details (for P9A/P10), tax payments, users and permissions. Old plain-text passwords are stored hashed.

## What's in it

| Menu | Screens |
|---|---|
| Setup | Company details · Monthly constants · P.A.Y.E. rates · N.H.I.F. rates · Past P.A.Y.E. rates and personal relief · Monthly tax payments · Departments · Sections · Sub-sections · Positions · Grades · Leave setup · Districts · Ethnic groups · ED (earnings and deductions) setup · Non-cash benefits · Pension schemes · Bank codes |
| Personnel | Employee list and search · Add / edit with tabs (personal, employment, other, payment, deductions and reliefs, housing) · Change staff number · Delete · Payroll history |
| Entries | Constant entries · Non-constant entries · Non-cash benefits · Batch entries · Gratuity payments |
| Routines | Run payroll (all or a range of staff, as often as needed) · Close month |
| Reports | Payslips (1, 2 or 3 a page) · Net pay list · Bank payment list · Paymaster · Net pay labels · P.A.Y.E. · N.S.S.F. · N.S.S.F. employer's contribution · N.H.I.F. · ED report · Coinage analysis · Departmental totals · Company totals · General ledger journal · Overpaid employees · Audit trail · P9A · P10 · P10A · N.H.I.F. and N.S.S.F. annual summaries · Bank codes |
| Security | Security categories · Users · Permissions matrix · Audit trail and sign-ins · Change password |

Every report prints from the browser (or saves as PDF) and most export to CSV for Excel.

## Payroll rules

The engine is in [`payroll/calc.py`](payroll/calc.py), with no database code, so the rules are easy to read and test.

* **ED input methods:** K = amount; H = hours × (basic ÷ monthly hours) × ratio (overtime 1.5, 2.0; absence −1); R = rate % of basic pay.
* **Categories:** E earnings, D deductions, L loans (instalment, balance, interest at the ED's ratio % a year on the balance), S savings (contribution and running balance), M lump sums.
* **Low-interest loans:** for a loan ED marked taxable, the gap between the prescribed rate (monthly constants) and the loan's rate on the balance is a taxable benefit.
* **N.S.S.F.:** with Tier I and Tier II limits set, rate % of pay up to the Tier I limit plus rate % of pay between the two limits (employer matches); with no tier limits, the old flat rate with a cap. It counts towards the pension relief.
* **S.H.I.F.:** rate % of gross with a monthly minimum, deducted before P.A.Y.E. With the SHIF rate at 0, the old N.H.I.F. band table is used instead (not deductible).
* **Affordable Housing Levy:** rate % of gross (employer matches), deducted before P.A.Y.E.
* **Pension:** scheme rates on basic, gross or basic + house allowance, with employee and company caps; relief limited by the constants.
* **Housing:** for housed staff, the higher of 15 % (10 % agricultural) of income or the rent the company pays, less rent recovered.
* **P.A.Y.E.:** band tax on taxable pay, less monthly personal relief and insurance relief; HOSP and mortgage (owner-occupier) interest reduce taxable pay up to their caps. Kept to the cent, or rounded down to the shilling like the old program when "Round down" is 1.
* **Rounding (current rules):** NSSF and taxable pay to the nearest shilling (halves to even, like Visual Basic), SHIF up to the next shilling, Housing Levy and P.A.Y.E. to the cent, as the 2025 release of the original program did.
* **Staff paid in US dollars:** set the employee's pay currency to USD and the USD rate in Monthly constants. Their entries are in USD; tax and contributions are worked out in KES at that rate, and net pay is paid in whole dollars.
* **Overdrawn:** if deductions exceed pay, net pay is 0 and the shortfall is carried to next month.
* **Gratuity:** spread over up to five past years and taxed at those years' rates and reliefs.
* **Close month:** archives entries, carries constant entries forward, takes loan instalments off balances (cleared loans drop off), adds savings, carries flagged benefits, moves to the next month.

`tests/test_payroll.py` checks the engine against payslips saved by the original program (for example: basic 50,000 + car benefit 20,000 + two loans → taxable 69,813, tax 16,038, P.A.Y.E. 14,876, net 30,559) and drives a whole month through the web app.

```bash
pip install pytest
python -m pytest -q
```

## Statutory rates

The demo data uses the rates in force in December 2026, kept in [`payroll/rates.py`](payroll/rates.py):

| Item | Rate |
|---|---|
| P.A.Y.E. (monthly) | 10% to 24,000 · 25% to 32,333 · 30% to 500,000 · 32.5% to 800,000 · 35% above |
| Personal relief | 2,400 a month |
| Insurance relief | 15% of premiums, up to 5,000 a month |
| S.H.I.F. | 2.75% of gross, minimum 300, deductible before P.A.Y.E. |
| Affordable Housing Levy | 1.5% of gross, employer matches, deductible before P.A.Y.E. |
| N.S.S.F. (year 4, from February 2026) | 6% + 6% employer; Tier I to 9,000 (540), Tier II to 108,000 (5,940) |
| Pension relief (with NSSF) | up to 30,000 a month |
| Mortgage interest | up to 30,000 a month |
| Low-interest loan benefit | KRA deemed rate 8% (set each quarter) |

Sources: [KRA notice on PAYE under the Tax Laws (Amendment) Act 2024](https://www.kra.go.ke/news-center/public-notices/2157-amendments-to-paye-computation-pursuant-to-the-tax-laws-amendment-act%2C-2024), [KRA tax rates 2026](https://paybillke.com/guides/kra-tax-rates-2026), [Kenya payroll deductions 2026](https://grandentry.co.ke/insights/kenya-payroll-deductions-2026), [Finance Act 2026 for employees](https://paybillke.com/guides/finance-act-2026-employees-kenya).

A database imported from an old `Payroll.mdb` keeps the old program's rates. Press **Load current Kenyan rates** on Setup → Monthly constants to switch it over, then re-run the payroll. When the law changes, edit the figures on that screen and on P.A.Y.E. rates (or in `rates.py`). NSSF limits after year 4 come by Gazette notice, and the deemed loan interest rate changes quarterly.

## Not carried over

* Daily time entries for casual staff, the SFI bank transfer file format and the fixed-format exports to Sun, QuickBooks, Pastel, Scala and Solomon. The bank payment list and the general ledger journal export to CSV instead.
* Crystal Reports layouts: reports are HTML pages that print and export to CSV.
* The original's housing calculation could not be read from the compiled program, so check housed employees after an import.
