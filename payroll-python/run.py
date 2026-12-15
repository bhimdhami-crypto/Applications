"""Start Mateen Payroll on http://127.0.0.1:5000

    python run.py                          # start (creates the database with demo data the first time)
    python run.py --import Payroll.mdb     # replace the database with the data in an original Payroll.mdb
    python run.py --reset                  # start again from the demo data
"""
import argparse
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
    args = ap.parse_args()

    app = create_app()
    db_path = app.config["DATABASE"]
    if args.reset:
        init_db(db_path, reset=True)
        print("Database reset to the demo data.")
    if args.mdb:
        init_db(db_path, mdb_file=args.mdb)
        print(f"Imported {args.mdb} into {db_path}")

    url = f"http://{'127.0.0.1' if args.host == '0.0.0.0' else args.host}:{args.port}"
    print(f"Mateen Payroll is running at {url}  (Ctrl+C to stop)")
    if not args.no_browser and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        webbrowser.open(url)
    try:
        from waitress import serve  # production-grade server when installed
        serve(app, host=args.host, port=args.port)
    except ImportError:
        app.run(host=args.host, port=args.port, debug=False)


if __name__ == "__main__":
    main()
