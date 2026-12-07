#!/usr/bin/env bash
set -euo pipefail

HOST="${MCP_LOCAL_HOST:-127.0.0.1}"
PORT="${MCP_LOCAL_PORT:-8765}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if python3 -c "import socket, sys; s=socket.socket(); s.settimeout(0.5); err=s.connect_ex(('127.0.0.1', int(sys.argv[1]))); s.close(); sys.exit(0 if err == 0 else 1)" "$PORT" 2>/dev/null; then
  echo "ERROR: Port $PORT is already in use (likely an older server.py instance)." >&2
  echo "Stop it first (e.g. \`pkill -f src/server.py\`) before starting the tunnel." >&2
  exit 1
fi

python3 src/server.py &
SERVER_PID=$!

cleanup() {
  if kill -0 "$SERVER_PID" 2>/dev/null; then
    kill "$SERVER_PID"
  fi
}
trap cleanup EXIT INT TERM

# Wait briefly to ensure our authenticated server.py bound cleanly before starting cloudflared
for _ in $(seq 1 20); do
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    wait "$SERVER_PID" || true
    echo "ERROR: src/server.py exited before startup completed; refusing to start cloudflared." >&2
    exit 1
  fi
  if python3 -c "import socket, sys; s=socket.socket(); s.settimeout(0.2); err=s.connect_ex((sys.argv[1], int(sys.argv[2]))); s.close(); sys.exit(0 if err == 0 else 1)" "$HOST" "$PORT" 2>/dev/null; then
    break
  fi
  sleep 0.1
done

cloudflared tunnel run 30664c83-c67c-4f6f-a8ad-3416fbd3802a
