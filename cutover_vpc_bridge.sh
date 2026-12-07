#!/usr/bin/env bash
set -euo pipefail

# Cutover script: dislodge prior dpdns.org/TUNNEL_SHARED_SECRET deployment
# and initialize simple-mcp-worker under the feat/workers-vpc-bridge regime.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

TARGET_BRANCH="feat/workers-vpc-bridge"
TUNNEL_ID="30664c83-c67c-4f6f-a8ad-3416fbd3802a"
HOST="${MCP_LOCAL_HOST:-127.0.0.1}"
PORT="${MCP_LOCAL_PORT:-8765}"
AUTO_COMMIT=false
DETACHED=false

for arg in "$@"; do
  case "$arg" in
    --commit)
      AUTO_COMMIT=true
      ;;
    --detached)
      DETACHED=true
      ;;
    *)
      echo "Usage: $0 [--commit] [--detached]" >&2
      exit 2
      ;;
  esac
done

echo "==> [1/5] Checking Git branch and working tree..."
CURRENT_BRANCH="$(git rev-parse --abbrev-ref HEAD)"
if [[ "$CURRENT_BRANCH" != "$TARGET_BRANCH" ]]; then
  echo "ERROR: Expected branch '$TARGET_BRANCH', but currently on '$CURRENT_BRANCH'." >&2
  exit 1
fi

echo "==> [2/5] Regenerating Worker types and running type-check..."
npm run cf-typegen
npm run type-check

if [[ -n "$(git status --porcelain)" ]]; then
  if [[ "$AUTO_COMMIT" == true ]]; then
    echo "==> Staging and committing local changes on $TARGET_BRANCH..."
    git add -A
    git commit -m "Sync docs, types, and cutover script for VPC bridge"
  else
    echo "ERROR: Working tree has uncommitted changes. Review 'git status' or re-run with --commit." >&2
    git status -s
    exit 1
  fi
fi

echo "==> [3/5] Dislodging obsolete TUNNEL_SHARED_SECRET (if present) and deploying Worker..."
if npx wrangler secret list 2>/dev/null | grep -q '"TUNNEL_SHARED_SECRET"'; then
  printf 'y\n' | npx wrangler secret delete TUNNEL_SHARED_SECRET
else
  echo "TUNNEL_SHARED_SECRET not found in Worker secrets; skipping delete."
fi

npm run deploy

restart_stack() {
  pkill -f "src/server.py" || true
  pkill -f "cloudflared tunnel run ${TUNNEL_ID}" || true
  sleep 1

  if python3 -c "import socket, sys; s=socket.socket(); s.settimeout(0.5); err=s.connect_ex((sys.argv[1], int(sys.argv[2]))); s.close(); sys.exit(0 if err == 0 else 1)" "$HOST" "$PORT" 2>/dev/null; then
    echo "ERROR: Port $PORT on $HOST is still in use after stopping src/server.py." >&2
    exit 1
  fi

  chmod +x start_stack.sh runner.sh
  exec ./start_stack.sh
}

if [[ "$DETACHED" == true ]]; then
  echo "==> [4/5] Scheduling detached local server and tunnel restart..."
  LOG_FILE="/tmp/simple-mcp-cutover.log"
  nohup setsid bash -c "sleep 1 && cd '$SCRIPT_DIR' && pkill -f 'src/server.py' || true; pkill -f 'cloudflared tunnel run ${TUNNEL_ID}' || true; sleep 1; chmod +x start_stack.sh runner.sh && exec ./start_stack.sh" > "$LOG_FILE" 2>&1 < /dev/null &
  echo "==> [5/5] Detached restart scheduled (log: $LOG_FILE)."
else
  echo "==> [4/5] Stopping prior local server and cloudflared tunnel processes..."
  echo "==> [5/5] Initializing server and tunnel under VPC bridge regime..."
  restart_stack
fi
