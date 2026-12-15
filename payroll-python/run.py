"""Start MFI Staff Management on http://127.0.0.1:5000

    python run.py                                   # start
    python run.py --import Payroll.mdb --company TS # replace one company's payroll with an original Payroll.mdb
    python run.py --import-staff "Staff Details.xlsx"  # load the HR staff register into all four companies
    python run.py --create-admin                    # add (or reset) an administrator login; asks for the password
    python run.py --make-test-data                  # copy the companies into instance/test-data with made-up
                                                    # pay for every month of 2025 and 2026 (real data untouched)
    python run.py --test-data                       # open that test copy on http://127.0.0.1:5001

Each company (DS, MDS, TS, CI) has its own database in instance/companies/.
"""
import argparse
import getpass
import os
import webbrowser

from payroll import create_app
from payroll.db import init_db


def main():
    ap = argparse.ArgumentParser(description="MFI Staff Management web portal")
    ap.add_argument("--host", default="127.0.0.1", help="127.0.0.1 = this computer only; 0.0.0.0 = the whole network")
    ap.add_argument("--port", type=int, default=None, help="default 5000, or 5001 with --test-data")
    ap.add_argument("--make-test-data", action="store_true", help="build the 2025-2026 test copy, then exit")
    ap.add_argument("--test-data", action="store_true", help="open the test copy instead of the real data")
    ap.add_argument("--import", dest="mdb", metavar="PAYROLL.MDB", help="load an original Payroll Plus database")
    ap.add_argument("--company", default="TS", help="company code for --import and --reset (DS, MDS, TS or CI)")
    ap.add_argument("--import-staff", dest="staff", metavar="STAFF.XLSX", help="load the HR staff details export")
    ap.add_argument("--reset", action="store_true", help="delete one company's database and reload the demo data")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--create-admin", action="store_true", help="add or reset an administrator login, then exit")
    args = ap.parse_args()

    if args.port is None:
        args.port = 5001 if args.test_data else 5000
    if args.make_test_data:
        from pathlib import Path
        from payroll.test_data import build
        real = create_app()
        target = Path(real.instance_path) / "test-data"
        print(f"Building test data in {target} (your real data is only read) ...")
        summary = build(real.config["COMPANIES"], target)
        for code, s_ in summary.items():
            print(f"  {code}: {s_['payslips']} payslips over {s_['periods']} months, gross {s_['gross']:,.2f}, PAYE {s_['paye']:,.2f}")
        print("Done. Open it with: python run.py --test-data   (or start_test_data_windows.bat)")
        return
    if args.test_data:
        from pathlib import Path
        from flask import Flask
        folder = Path(Flask("payroll", instance_relative_config=True).instance_path) / "test-data"
        if not (folder / "companies.json").exists():
            raise SystemExit("There is no test data yet. Run: python run.py --make-test-data")
        app = create_app({"COMPANY_DIR": str(folder), "TEST_DATA": True})
    else:
        app = create_app()
    companies = app.config["COMPANIES"]
    target = next((c for c in companies if c["code"] == args.company.upper()), None)
    if (args.reset or args.mdb) and not target:
        raise SystemExit(f"No company {args.company}. Use one of: {', '.join(c['code'] for c in companies)}")
    if args.reset:
        init_db(target["path"], reset=True)
        print(f"{target['name']}: database reset to the demo data.")
    if args.mdb:
        init_db(target["path"], mdb_file=args.mdb)
        from payroll.companies import _rename
        _rename(target)
        print(f"Imported {args.mdb} into {target['name']}")
    if args.staff:
        from payroll.staff_import import import_staff
        summary = import_staff(args.staff, companies)
        print(f"Read {summary['rows']} staff rows.")
        for c in companies:
            s = summary["by_company"][c["code"]]
            print(f"  {c['name']}: {s['added']} added, {s['updated']} updated")
        for key, label in (("paid_elsewhere", "Paid by a different company from the HR file"),
                           ("status_differs", "Status differs between HR and payroll"),
                           ("unknown_company", "Skipped, company not in the group")):
            if summary[key]:
                print(f"  {label}: {len(summary[key])}")
                for line in summary[key]:
                    print(f"    {line}")

    if args.create_admin:
        create_admin(companies)
        return

    url = f"http://{'127.0.0.1' if args.host == '0.0.0.0' else args.host}:{args.port}"
    label = "MFI Staff Management (TEST DATA)" if args.test_data else "MFI Staff Management"
    print(f"{label} is running at {url}  (Ctrl+C to stop)")
    if not args.no_browser and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        webbrowser.open(url)
    try:
        from waitress import serve  # production-grade server when installed
        serve(app, host=args.host, port=args.port)
    except ImportError:
        app.run(host=args.host, port=args.port, debug=False)


def create_admin(companies: list[dict]):
    """Ask for a user name and password and save them as a login in the administrators' category,
    in every company of the group."""
    from werkzeug.security import generate_password_hash
    from payroll.companies import sync_security
    from payroll.db import connect

    db_path = companies[0]["path"]
    conn = connect(db_path)
    cat = conn.execute("SELECT code, description FROM security_categories ORDER BY code LIMIT 1").fetchone()
    if not cat:
        conn.execute("INSERT INTO security_categories VALUES ('01', 'Admins')")
        cat = {"code": "01", "description": "Admins"}
    name = input("Administrator user name: ").strip()
    if not name:
        raise SystemExit("No user name given; nothing changed.")
    while True:
        pw = getpass.getpass("Password (at least 8 characters, not shown): ")
        if len(pw) < 8:
            print("Too short.")
        elif pw != getpass.getpass("Password again: "):
            print("The two passwords differ.")
        else:
            break
    row = conn.execute("SELECT code FROM users WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
    if row:
        conn.execute("UPDATE users SET password_hash = ?, category = ? WHERE code = ?",
                     (generate_password_hash(pw), cat["code"], row["code"]))
        print(f"Updated {name}: password changed, now in {cat['description']}.")
    else:
        codes = [r[0] for r in conn.execute("SELECT code FROM users")]
        n = 1
        while f"A{n:02d}" in codes:
            n += 1
        conn.execute("INSERT INTO users VALUES (?,?,?,?)", (f"A{n:02d}", name, generate_password_hash(pw), cat["code"]))
        print(f"Created administrator {name}.")
    conn.execute("INSERT INTO audit_log (user, action, detail) VALUES ('console', 'Create admin login', ?)", (name,))
    conn.commit()
    conn.close()
    sync_security(companies, db_path)
    if len(companies) > 1:
        print("The login works in every company: " + ", ".join(c["name"] for c in companies))


if __name__ == "__main__":
    main()
