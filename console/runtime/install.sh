#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
if (( EUID == 0 )); then
    echo "Run as your regular desktop user. See README.md." >&2
    exit 1
fi
for command in python3 fuser ip; do
    command -v "$command" >/dev/null || { echo "Missing $command. See README.md." >&2; exit 1; }
done
python3 -c 'import sys; assert (3,10) <= sys.version_info < (3,13), "Choose Python 3.10–3.12"'
if python3 -c 'import ensurepip' 2>/dev/null; then
    python3 -m venv .venv
elif python3 -c 'import virtualenv' 2>/dev/null; then
    python3 -m virtualenv --no-download .venv
else
    echo "Missing Python venv support. Install python3-venv and repeat the installer." >&2
    exit 1
fi
unset PYTHONPATH PYTHONHOME
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
echo "Running offline tests only. No arm or CAN interface will be opened."
.venv/bin/python -B -m unittest -v
.venv/bin/python -B evt.py demo --sim
echo 'Offline checks complete. Activate with source .venv/bin/activate'
