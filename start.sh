#!/usr/bin/env bash
# Starts Tabber on Linux or macOS. Usage: ./start.sh [console]    (console keeps the output in this terminal)
cd "$(dirname "$0")" || exit 1

# Stop a Tabber that is already running, so this launch gets the latest code.
pid=$(lsof -ti tcp:8000 -sTCP:LISTEN 2>/dev/null | head -n1)
if [ -n "$pid" ]; then
  if ps -p "$pid" -o command= | grep -q 'run\.py'; then kill "$pid"; sleep 1
  else echo "Port 8000 is being used by another program."; exit 1; fi
fi

command -v uv >/dev/null 2>&1 || { echo "Install uv first: https://docs.astral.sh/uv/"; exit 1; }
command -v ffmpeg >/dev/null 2>&1 || echo "Note: ffmpeg is not installed. Install it with your package manager (apt, dnf, brew) or some audio files won't load."
[ -x .venv/bin/python ] || uv venv -p 3.11 .venv || exit 1

# Linux would otherwise download the GPU build of PyTorch (several GB more). Use the CPU build.
extra=""; [ "$(uname -s)" = "Linux" ] && extra="--extra-index-url https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match"
uv pip install -q -p .venv/bin/python -r requirements.txt --override overrides.txt $extra || exit 1

if [ "$1" = "console" ]; then exec .venv/bin/python run.py --console
else nohup .venv/bin/python run.py >/dev/null 2>&1 & echo "Tabber is starting at http://127.0.0.1:8000"; fi
