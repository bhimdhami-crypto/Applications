# Mateen Payroll (Python web portal)

A Python rewrite of the **Payroll Plus** desktop payroll (Visual Basic 6 + Microsoft Access + Crystal Reports, 2009) as a web portal that runs on your own computer at **http://127.0.0.1:5000**.

It keeps the original's menus and payroll rules (Kenyan P.A.Y.E., N.S.S.F., N.H.I.F., pensions, loans, savings, non-cash benefits, gratuity), keeps the original data model, and can load an existing `Payroll.mdb` directly.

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
| `python run.py --import "C:\Program Files\Payroll Plus\Payroll.mdb"` | Replace the database with the data in an original Payroll Plus database |
| `python run.py --reset` | Start again from the demo data |

The database is `instance/payroll.sqlite`. Back it up by copying that file. Set `PAYROLL_DB` to keep it somewhere else.

### Importing an existing Payroll.mdb

* **Windows:** `pip install pyodbc`. The Microsoft Access Database Engine must be installed (it comes with Office; otherwise install the free *Microsoft Access Database Engine 2016 Redistributable* matching your Python's 32/64-bit).
* **macOS / Linux:** install `mdbtools` (`brew install mdbtools` or `apt install mdbtools`).

The import brings over company details, monthly constants, P.A.Y.E./N.H.I.F. tables and the five past years' rates, the whole company structure, ED setup, benefits, pension schemes, bank codes, employees, the current month's entries, archived entries, past months' tax details (for P9A/P10), tax payments, users and permissions. Old plain-text passwords are stored hashed.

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
* **N.S.S.F.:** rate % of gross, capped; it is also a pension relief.
* **Pension:** scheme rates on basic, gross or basic + house allowance, with employee and company caps; relief limited by the constants.
* **Housing:** for housed staff, the higher of 15 % (10 % agricultural) of income or the rent the company pays, less rent recovered.
* **P.A.Y.E.:** band tax on taxable pay (rounded down to the shilling), less monthly personal relief and insurance relief; HOSP and owner-occupier interest reduce taxable pay up to their caps.
* **N.H.I.F.:** amount from the band the gross falls in.
* **Overdrawn:** if deductions exceed pay, net pay is 0 and the shortfall is carried to next month.
* **Gratuity:** spread over up to five past years and taxed at those years' rates and reliefs.
* **Close month:** archives entries, carries constant entries forward, takes loan instalments off balances (cleared loans drop off), adds savings, carries flagged benefits, moves to the next month.

`tests/test_payroll.py` checks the engine against payslips saved by the original program (for example: basic 50,000 + car benefit 20,000 + two loans → taxable 69,813, tax 16,038, P.A.Y.E. 14,876, net 30,559) and drives a whole month through the web app.

```bash
pip install pytest
python -m pytest -q
```

## Not carried over

* **Rates are the ones you enter.** The demo data has the 2008 Kenyan rates from the original database. Current Kenyan law (SHIF instead of NHIF, the Affordable Housing Levy, tiered NSSF, today's P.A.Y.E. bands and relief) needs the rates updated, and SHIF/Housing Levy added as deductions.
* Daily time entries for casual staff, the SFI bank transfer file format and the fixed-format exports to Sun, QuickBooks, Pastel, Scala and Solomon. The bank payment list and the general ledger journal export to CSV instead.
* Crystal Reports layouts: reports are HTML pages that print and export to CSV.
* The original's housing calculation could not be read from the compiled program, so check housed employees after an import.
