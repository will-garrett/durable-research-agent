#!/usr/bin/env bash
# Start Restate server (prefers local binary; falls back to docker compose).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BIN_DIR="${DRA_RESTATE_BIN_DIR:-/tmp/restate-bin}"
SERVER="${BIN_DIR}/restate-server-x86_64-unknown-linux-musl/restate-server"
DATA_DIR="${DRA_RESTATE_DATA:-$ROOT/.data/restate}"
mkdir -p "$DATA_DIR"

if [[ -x "$SERVER" ]]; then
  echo "Starting Restate binary: $SERVER"
  exec "$SERVER" --node-name durable-research --base-dir "$DATA_DIR"
fi

if command -v docker >/dev/null 2>&1; then
  echo "Starting Restate via docker compose"
  cd "$ROOT"
  exec docker compose up restate
fi

echo "ERROR: Restate binary not found at $SERVER and Docker unavailable." >&2
echo "Download: https://github.com/restatedev/restate/releases/tag/v1.8.2" >&2
exit 1
