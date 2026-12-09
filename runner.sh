#!/usr/bin/env bash
set -euo pipefail

cd /mnt/c/Users/samue/Documents/GitHub/simple-mcp-worker-standalone

# 1. Stop any existing server.py process holding port 8765
pkill -f "src/server.py" || true

# 2. Run all .py scripts in ./src (running server.py in the foreground last)
for script in ./src/*.py; do
  [[ -e "$script" ]] || continue
  if [[ "$(basename "$script")" == "server.py" ]]; then
    continue
  fi
  echo "Starting $script in background..."
  python3 "$script" &
done

if [[ -f "./src/server.py" ]]; then
  echo "Starting ./src/server.py..."
  exec python3 ./src/server.py
fi
