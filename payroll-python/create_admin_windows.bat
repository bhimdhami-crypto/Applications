@echo off
rem Add an administrator login to Mateen Payroll. You type the password; it is stored only as a hash.
cd /d "%~dp0"
if not exist .venv (
  py -3 -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install -r requirements.txt
)
.venv\Scripts\python run.py --create-admin
pause
