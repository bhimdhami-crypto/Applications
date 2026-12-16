@echo off
rem Add an administrator login to MFI Staff Management. You type the password; it is stored only as a hash.
cd /d "%~dp0"
title MFI Staff Management
if not exist .venv (
  py -3 -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install -r requirements.txt
) else (
  .venv\Scripts\python -m pip install -q --disable-pip-version-check -r requirements.txt >nul 2>&1
)
.venv\Scripts\python run.py --create-admin
pause
