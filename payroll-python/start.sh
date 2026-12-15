#!/usr/bin/env sh
# MFI Staff Management: first run creates a Python virtual environment and installs Flask.
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
fi
exec .venv/bin/python run.py "$@"
