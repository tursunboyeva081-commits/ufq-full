#!/usr/bin/env bash
# Linux / macOS: bitta buyruq bilan o'rnatish.  ./setup.sh
set -e
cd "$(dirname "$0")"
command -v python3 >/dev/null || { echo "Python 3.10+ topilmadi. https://www.python.org/downloads/"; exit 1; }
python3 -c 'import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)' || { echo "Python 3.10+ kerak"; exit 1; }
[ -d venv ] || python3 -m venv venv
. venv/bin/activate
pip install -q --upgrade pip
pip install -q -r requirements.txt
python setup_env.py
echo "--- testlar ---"; python -m pytest -q -p no:warnings
echo "--- tekshiruv ---"; python doctor.py || true
echo
echo "Tayyor. Ishga tushirish:  . venv/bin/activate && python run.py"
