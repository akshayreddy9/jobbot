#!/bin/bash
# Start JobBot. Keep the Terminal window open while you use it.
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "JobBot is not installed yet. Run:  bash install_mac.sh"
  exit 1
fi
exec .venv/bin/python run.py "$@"
