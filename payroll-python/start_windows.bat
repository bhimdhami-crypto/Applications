@echo off
rem MFI Staff Management: first run creates a Python virtual environment and installs Flask.
cd /d "%~dp0"
title MFI Staff Management
if not exist .venv (
  echo Setting up for the first time...
  py -3 -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\python -m pip install -r requirements.txt
) else (
  .venv\Scripts\python -m pip install -q --disable-pip-version-check -r requirements.txt >nul 2>&1
)
.venv\Scripts\python run.py %*
pause
