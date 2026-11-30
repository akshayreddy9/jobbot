#!/bin/bash
# JobBot installer for macOS. In Terminal:  bash install_mac.sh
set -e
cd "$(dirname "$0")"
echo
echo " === Installing JobBot ==="
echo

# ---- 1. Find Python 3.11 or newer ----
PY=""
for candidate in python3.13 python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1 && \
     "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
    PY="$candidate"
    break
  fi
done

# ---- 2. Create the private Python environment (.venv) ----
if [ ! -x .venv/bin/python ]; then
  if [ -n "$PY" ]; then
    echo "Using $PY"
    "$PY" -m venv .venv
  elif command -v uv >/dev/null 2>&1; then
    echo "Python not found, using uv to set it up..."
    uv venv .venv --python 3.12 --seed
  else
    echo " Python 3.11 or newer was not found."
    echo " Download it from https://www.python.org/downloads/ , install it, then run this again."
    exit 1
  fi
fi

# ---- 3. Packages and the browser used for PDFs and form filling ----
echo "Installing packages (this takes a few minutes the first time)..."
.venv/bin/python -m pip --version >/dev/null 2>&1 || .venv/bin/python -m ensurepip --upgrade >/dev/null
.venv/bin/python -m pip install --upgrade pip >/dev/null 2>&1 || true
.venv/bin/python -m pip install -r requirements.txt
echo "Installing the Chromium browser..."
.venv/bin/python -m playwright install chromium

# ---- 4. Folders and your personal files ----
mkdir -p data/logs output/resumes output/screenshots
[ -f profile.yaml ] || cp profile.example.yaml profile.yaml
[ -f config.yaml ] || cp config.example.yaml config.yaml
chmod +x start_mac.sh

echo
echo " === Done! ==="
echo " Start JobBot with:  ./start_mac.sh"
echo
