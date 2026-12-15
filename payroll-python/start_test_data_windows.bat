@echo off
rem MFI Staff Management, TEST copy: made-up pay for every month of 2025 and 2026, on http://127.0.0.1:5001
rem Your real data (port 5000) is only read, never changed. Run with "rebuild" to make the test copy again.
cd /d "%~dp0"
title MFI Staff Management (TEST DATA)
if not exist .venv (
  py -3 -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install -r requirements.txt
)
if /i "%1"=="rebuild" .venv\Scripts\python run.py --make-test-data
if not exist instance\test-data\companies.json .venv\Scripts\python run.py --make-test-data
.venv\Scripts\python run.py --test-data
pause
