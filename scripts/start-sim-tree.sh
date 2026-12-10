#!/usr/bin/env bash
# Starts the demo simulator from another working tree of this repository (a Git worktree), so a branch can be
# looked at on screen before it is merged. The tree's path is read from data/sim-tree.txt in this folder; with no
# such file, this folder's own tree is used. Port 8040, data in data/sim-tree (this folder), 96 demo printers.
#   echo /path/to/worktree > data/sim-tree.txt     then start "printfarm-sim-tree" (.claude/launch.json)
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PRINTFARM_SIM_TREE_PORT:-8040}"  # the variable is for the test; .claude/launch.json expects 8040
# Before anything is touched: a second start while one runs must not empty the running one's data/sim-tree
# (quality review 2026-12-10, it happened twice).
if python3 - "$PORT" <<'PY'
import socket, sys
s = socket.socket()
s.settimeout(0.5)
sys.exit(0 if s.connect_ex(("127.0.0.1", int(sys.argv[1]))) == 0 else 1)
PY
then
  echo "Port $PORT is already in use, probably by another printfarm-sim-tree. Stop that one first; its data in data/sim-tree is left as it is." >&2
  exit 1
fi
TREE="$HERE"
if [ -f "$HERE/data/sim-tree.txt" ]; then
  TREE="$(head -n 1 "$HERE/data/sim-tree.txt")"
fi
if [ ! -x "$TREE/scripts/start-sim.sh" ]; then
  echo "No printfarm tree at '$TREE' (data/sim-tree.txt)." >&2
  exit 1
fi
if [ ! -e "$TREE/.venv" ] && [ -e "$HERE/.venv" ]; then
  echo "The tree at '$TREE' has no .venv; linking this folder's, as a new worktree gets." >&2
  ln -s "$HERE/.venv" "$TREE/.venv"
fi
# A new tree starts on fresh data: a branch with a newer database must not leave it behind for an older one.
if [ "$(cat "$HERE/data/sim-tree/.tree" 2>/dev/null)" != "$TREE" ]; then
  rm -rf "$HERE/data/sim-tree"
fi
mkdir -p "$HERE/data/sim-tree"
echo "$TREE" > "$HERE/data/sim-tree/.tree"
echo "Simulator from: $TREE ($(git -C "$TREE" rev-parse --abbrev-ref HEAD 2>/dev/null || echo '?'))" >&2
export PRINTFARM_PORT="$PORT" PRINTFARM_DATA_DIR="$HERE/data/sim-tree" PRINTFARM_REQUIRE_LOGIN=off
export PRINTFARM_SIM_FLEET="${PRINTFARM_SIM_FLEET-config/demo-fleet.json}"
exec "$TREE/scripts/start-sim.sh"
