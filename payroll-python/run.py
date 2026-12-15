"""Start Mateen Payroll on http://127.0.0.1:5000

    python run.py                          # start (creates the database with demo data the first time)
    python run.py --import Payroll.mdb     # replace the database with the data in an original Payroll.mdb
    python run.py --reset                  # start again from the demo data
    python run.py --create-admin           # add (or reset) an administrator login; asks for the password
"""
import argparse
import getpass
import os
import webbrowser

from payroll import create_app
from payroll.db import init_db


def main():
    ap = argparse.ArgumentParser(description="Mateen Payroll web portal")
    ap.add_argument("--host", default="127.0.0.1", help="127.0.0.1 = this computer only; 0.0.0.0 = the whole network")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--import", dest="mdb", metavar="PAYROLL.MDB", help="load an original Payroll Plus database")
    ap.add_argument("--reset", action="store_true", help="delete the database and reload the demo data")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--create-admin", action="store_true", help="add or reset an administrator login, then exit")
    args = ap.parse_args()

    app = create_app()
    db_path = app.config["DATABASE"]
    if args.reset:
        init_db(db_path, reset=True)
        print("Database reset to the demo data.")
    if args.mdb:
        init_db(db_path, mdb_file=args.mdb)
        print(f"Imported {args.mdb} into {db_path}")

    if args.create_admin:
        create_admin(db_path)
        return

    url = f"http://{'127.0.0.1' if args.host == '0.0.0.0' else args.host}:{args.port}"
    print(f"Mateen Payroll is running at {url}  (Ctrl+C to stop)")
    if not args.no_browser and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        webbrowser.open(url)
    try:
        from waitress import serve  # production-grade server when installed
        serve(app, host=args.host, port=args.port)
    except ImportError:
        app.run(host=args.host, port=args.port, debug=False)


def create_admin(db_path: str):
    """Ask for a user name and password and save them as a login in the administrators' category."""
    from werkzeug.security import generate_password_hash
    from payroll.db import connect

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


if __name__ == "__main__":
    main()
