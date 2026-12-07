#!/usr/bin/env bash
# Starts the printfarm app with simulated printers on http://127.0.0.1:8000
# The first run creates .venv and installs locked dependencies (needs the network once).
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-python3}"
if [ ! -x .venv/bin/python ]; then
  "$PY" -m venv .venv
  .venv/bin/pip install -q --upgrade pip
fi
if ! .venv/bin/python -c "import fastapi, uvicorn, jinja2, httpx, cryptography, argon2, multipart" 2>/dev/null; then
  .venv/bin/pip install -q -r requirements.txt
fi

export PRINTFARM_SIM_FLEET="${PRINTFARM_SIM_FLEET-config/sim-fleet.json}"
exec .venv/bin/python -m uvicorn app.main:app \
  --host "${PRINTFARM_HOST:-127.0.0.1}" --port "${PRINTFARM_PORT:-8000}" --workers 1
