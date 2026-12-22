#!/usr/bin/env bash
# End-to-end crash-recovery demo against REAL Restate + fixture SearXNG/Crawl.
# Proves zero duplicate fetches via external HTTP request counters (not app badges).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

export DRA_MODE="${DRA_MODE:-fixture}"
export DRA_DATA_DIR="${DRA_DATA_DIR:-$ROOT/.data/demo}"
export DRA_SEARXNG_URL="${DRA_SEARXNG_URL:-http://127.0.0.1:8100}"
export DRA_CRAWL_URL="${DRA_CRAWL_URL:-http://127.0.0.1:8101}"
export DRA_RESTATE_INGRESS="${DRA_RESTATE_INGRESS:-http://127.0.0.1:8080}"
export DRA_RESTATE_ADMIN="${DRA_RESTATE_ADMIN:-http://127.0.0.1:9070}"
export DRA_WORKER_PORT="${DRA_WORKER_PORT:-9080}"
export DRA_WORKER_URL="${DRA_WORKER_URL:-http://127.0.0.1:9080}"
export DRA_GATEWAY_PORT="${DRA_GATEWAY_PORT:-8000}"
export DRA_RESTATE_BIN_DIR="${DRA_RESTATE_BIN_DIR:-/tmp/restate-bin}"
# Always pause after crawl_1 so we kill between journaled steps (not mid-ctx.run).
# Ignore a parent shell's DRA_CRASH_WINDOW_SECS=0 from interactive stacks.
if [[ -z "${DRA_FORCE_CRASH_WINDOW:-}" ]]; then
  export DRA_CRASH_WINDOW_SECS=8
fi
export DRA_RESTATE_DATA="${DRA_RESTATE_DATA:-$DRA_DATA_DIR/restate}"
export PATH="${HOME}/.local/bin:/usr/local/bin:${PATH}"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
PYTHON="${PYTHON:-python3}"
command -v "$PYTHON" >/dev/null || PYTHON=python

PID_DIR="$ROOT/.demo-pids"
TMP="$PID_DIR/tmp"
mkdir -p "$PID_DIR" "$TMP" "$DRA_DATA_DIR"
rm -f "$DRA_DATA_DIR/outbox.sqlite3"
rm -rf "$DRA_RESTATE_DATA"
mkdir -p "$DRA_RESTATE_DATA"

log() { printf '\n==> %s\n' "$*"; }
ok() { printf '    ✓ %s\n' "$*"; }
fail() { printf '    ✗ %s\n' "$*" >&2; exit 1; }

cleanup() {
  set +e
  for f in "$PID_DIR"/*.pid; do
    [[ -f "$f" ]] || continue
    pid=$(cat "$f" 2>/dev/null || true)
    if [[ -n "${pid:-}" ]] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      sleep 0.2
      kill -9 "$pid" 2>/dev/null || true
    fi
  done
}
trap cleanup EXIT

wait_http() {
  local url="$1" name="$2" n="${3:-60}"
  for _ in $(seq 1 "$n"); do
    if curl -fsS "$url" >/dev/null 2>&1; then
      ok "$name ready ($url)"
      return 0
    fi
    sleep 0.5
  done
  fail "$name not ready: $url"
}

ensure_restate_binary() {
  local server="$DRA_RESTATE_BIN_DIR/restate-server-x86_64-unknown-linux-musl/restate-server"
  if [[ -x "$server" ]]; then
    return 0
  fi
  log "Downloading Restate server 1.8.2"
  mkdir -p "$DRA_RESTATE_BIN_DIR"
  curl -fsSL -o /tmp/restate-server.tar.xz \
    "https://github.com/restatedev/restate/releases/download/v1.8.2/restate-server-x86_64-unknown-linux-musl.tar.xz"
  tar -xf /tmp/restate-server.tar.xz -C "$DRA_RESTATE_BIN_DIR"
}

log "Verification mode: REAL Restate server binary + fixture SearXNG/Crawl"
log "(deterministic offline providers; synthesis uses deterministic_fallback unless OPENAI_API_KEY is set)"

ensure_restate_binary

kill_port() {
  local port="$1"
  if command -v fuser >/dev/null 2>&1; then
    fuser -k "${port}/tcp" 2>/dev/null || true
  fi
  if command -v lsof >/dev/null 2>&1; then
    local pids
    pids=$(lsof -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)
    if [[ -n "${pids:-}" ]]; then
      kill -9 $pids 2>/dev/null || true
    fi
  fi
}
for port in 8080 9070 9080 8000 8100 8101; do
  kill_port "$port"
done
# Also stop any leftover agent/restate processes from prior demos
pkill -f 'restate-server.*durable-research' 2>/dev/null || true
pkill -f 'python3 -m agent.worker' 2>/dev/null || true
pkill -f 'python3 -m agent.app' 2>/dev/null || true
sleep 1

log "Starting fixture SearXNG (:8100) + Crawl (:8101)"
"$PYTHON" - <<'PY' >"$PID_DIR/fixtures.log" 2>&1 &
from agent.fixtures import create_searxng_app, create_crawl_app, RequestCounter
import uvicorn, threading
sc, cc = RequestCounter(), RequestCounter()
threading.Thread(
    target=lambda: uvicorn.run(create_searxng_app(sc), host="127.0.0.1", port=8100, log_level="warning"),
    daemon=True,
).start()
uvicorn.run(create_crawl_app(cc), host="127.0.0.1", port=8101, log_level="warning")
PY
echo $! >"$PID_DIR/fixtures.pid"
wait_http "$DRA_SEARXNG_URL/healthz" "fixture search"
wait_http "$DRA_CRAWL_URL/healthz" "fixture crawl"
curl -fsS -X POST "$DRA_SEARXNG_URL/__reset" >/dev/null
curl -fsS -X POST "$DRA_CRAWL_URL/__reset" >/dev/null

log "Starting Restate server"
./scripts/start_restate.sh >"$PID_DIR/restate.log" 2>&1 &
echo $! >"$PID_DIR/restate.pid"
for _ in $(seq 1 90); do
  if curl -fsS "$DRA_RESTATE_ADMIN/deployments" >/dev/null 2>&1; then
    ok "Restate admin API up"
    break
  fi
  sleep 0.5
done
curl -fsS "$DRA_RESTATE_ADMIN/deployments" >/dev/null || fail "Restate admin never became ready"

log "Starting Restate worker (DRA_CRASH_WINDOW_SECS=$DRA_CRASH_WINDOW_SECS)"
env DRA_CRASH_WINDOW_SECS="$DRA_CRASH_WINDOW_SECS" \
  "$PYTHON" -m agent.worker >"$PID_DIR/worker.log" 2>&1 &
WORKER_PID=$!
echo "$WORKER_PID" >"$PID_DIR/worker.pid"
ok "worker PID=$WORKER_PID"
sleep 1.5
./scripts/register_deployment.sh | tee "$TMP/deploy1.txt"

log "Starting gateway"
"$PYTHON" -m agent.app >"$PID_DIR/gateway.log" 2>&1 &
echo $! >"$PID_DIR/gateway.pid"
wait_http "http://127.0.0.1:${DRA_GATEWAY_PORT}/api/healthz" "gateway"

QUESTION="How do Restate, SearXNG, Crawl4AI, and AG-UI combine for crash-proof research?"
log "Starting research run"
curl -fsS -X POST "http://127.0.0.1:${DRA_GATEWAY_PORT}/api/research" \
  -H 'content-type: application/json' \
  -d "{\"question\":\"$QUESTION\",\"max_sources\":3}" >"$TMP/start.json"
RUN_ID=$("$PYTHON" -c 'import json; print(json.load(open("'"$TMP"'/start.json"))["run_id"])')
ok "run_id=$RUN_ID"

log "Waiting until search + crawl_0 + crawl_1 complete with crawl HTTP count == 2"
READY=0
for _ in $(seq 1 150); do
  curl -fsS "http://127.0.0.1:${DRA_GATEWAY_PORT}/api/runs/${RUN_ID}/state" >"$TMP/state.json"
  curl -fsS "http://127.0.0.1:${DRA_GATEWAY_PORT}/api/fixtures/counts" >"$TMP/counts_before.json"
  if "$PYTHON" - "$TMP/state.json" "$TMP/counts_before.json" <<'PY'
import json, sys
s=json.load(open(sys.argv[1]))["state"]
c=json.load(open(sys.argv[2]))
names=[x.get("name") for x in (s.get("steps") or [])]
crawl=c["crawl"]["counts"].get("crawl", 0)
ok = ("search" in names and "crawl_0" in names and "crawl_1" in names and crawl == 2)
raise SystemExit(0 if ok else 1)
PY
  then
    ok "progress: search + crawl_0 + crawl_1 journaled; crawl HTTP count == 2 (crash window)"
    READY=1
    break
  fi
  sleep 0.2
done
[[ "$READY" == "1" ]] || fail "never reached crawl==2 window (increase DRA_CRASH_WINDOW_SECS)"

"$PYTHON" - "$TMP/counts_before.json" <<'PY'
import json, sys
c=json.load(open(sys.argv[1]))
print("    counts before kill:", json.dumps(c))
search=c["search"]["counts"].get("search", 0)
crawl=c["crawl"]["counts"].get("crawl", 0)
assert search == 1, f"expected search=1 before kill, got {search}"
assert crawl == 2, f"expected crawl==2 before kill (window after crawl_1), got {crawl}"
print(f"    ✓ external counters before kill: search={search}, crawl={crawl}")
PY

log "Killing worker mid-crawl PID=$WORKER_PID"
kill -9 "$WORKER_PID"
sleep 1
if kill -0 "$WORKER_PID" 2>/dev/null; then
  fail "worker still alive after kill -9"
fi
ok "worker $WORKER_PID killed"

log "Restarting worker (Restate resumes from next unfinished journaled step)"
env DRA_CRASH_WINDOW_SECS="$DRA_CRASH_WINDOW_SECS" \
  "$PYTHON" -m agent.worker >"$PID_DIR/worker2.log" 2>&1 &
WORKER2_PID=$!
echo "$WORKER2_PID" >"$PID_DIR/worker.pid"
ok "new worker PID=$WORKER2_PID"
sleep 1.5
./scripts/register_deployment.sh | tee "$TMP/deploy2.txt" || true

log "Waiting for HITL pause (awaiting_approval)"
HITL_OK=0
for _ in $(seq 1 150); do
  curl -fsS "http://127.0.0.1:${DRA_GATEWAY_PORT}/api/runs/${RUN_ID}/state" >"$TMP/state.json"
  if "$PYTHON" - "$TMP/state.json" <<'PY'
import json, sys
s=json.load(open(sys.argv[1]))["state"]
raise SystemExit(0 if s.get("awaiting_approval") or s.get("phase")=="awaiting_approval" else 1)
PY
  then
    ok "HITL gate reached — Approve Sources available"
    HITL_OK=1
    break
  fi
  sleep 0.35
done
[[ "$HITL_OK" == "1" ]] || fail "HITL gate never reached after worker restart (see worker2.log)"

curl -fsS "http://127.0.0.1:${DRA_GATEWAY_PORT}/api/fixtures/counts" >"$TMP/counts_mid.json"
"$PYTHON" - "$TMP/counts_before.json" "$TMP/counts_mid.json" <<'PY'
import json, sys
mid=json.load(open(sys.argv[2]))
ms=mid["search"]["counts"].get("search",0)
mc=mid["crawl"]["counts"].get("crawl",0)
print(f"    counts after resume (pre-approve): search={ms}, crawl={mc}")
assert ms == 1, f"DUPLICATE SEARCH after resume: {ms}"
by=mid["crawl"]["by_url"]
for url, n in by.items():
    assert n == 1, f"duplicate crawl for {url}: {n}"
print("    ✓ search still 1; each crawled URL hit exactly once (journal replay for completed steps)")
PY

log "Approving sources (HITL)"
curl -fsS -X POST "http://127.0.0.1:${DRA_GATEWAY_PORT}/api/runs/${RUN_ID}/approve" \
  -H 'content-type: application/json' \
  -d '{"approved":true}' >/dev/null
ok "Approve Sources submitted"

log "Waiting for synthesis / finished"
for _ in $(seq 1 150); do
  curl -fsS "http://127.0.0.1:${DRA_GATEWAY_PORT}/api/runs/${RUN_ID}/state" >"$TMP/state.json"
  if "$PYTHON" - "$TMP/state.json" <<'PY'
import json, sys
s=json.load(open(sys.argv[1]))["state"]
raise SystemExit(0 if s.get("phase")=="finished" and s.get("dossier") else 1)
PY
  then
    ok "dossier complete"
    break
  fi
  sleep 0.35
done

curl -fsS "http://127.0.0.1:${DRA_GATEWAY_PORT}/api/fixtures/counts" >"$TMP/counts_after.json"
"$PYTHON" - "$TMP/state.json" "$TMP/counts_after.json" "$WORKER_PID" "$WORKER2_PID" <<'PY'
import json, sys
state=json.load(open(sys.argv[1]))["state"]
counts=json.load(open(sys.argv[2]))
killed, restarted = sys.argv[3], sys.argv[4]
search=counts["search"]["counts"].get("search", 0)
crawl=counts["crawl"]["counts"].get("crawl", 0)
by=counts["crawl"]["by_url"]
print()
print("======== DEMO RESULT ========")
print(f"run_id:               {state.get('run_id')}")
print(f"worker killed PID:    {killed}")
print(f"worker restarted PID: {restarted}")
print(f"synthesis_mode:       {state.get('synthesis_mode')}")
print(f"phase:                {state.get('phase')}")
print(f"external search hits: {search} (expect 1)")
print(f"external crawl hits:  {crawl} (expect 3)")
print("per-URL crawl counts:")
for u,n in sorted(by.items()):
    print(f"  {n}×  {u}")
assert search == 1, f"search duplicates: {search}"
assert crawl == 3, f"expected exactly 3 crawl calls, got {crawl}"
assert all(n == 1 for n in by.values()), by
dossier = state.get("dossier") or ""
assert "Synthesis mode:" in dossier
assert "deterministic_fallback" in dossier or "live_llm" in dossier
print()
print("--- dossier excerpt ---")
print("\n".join(dossier.splitlines()[:20]))
print("============================")
print("PASS: crash mid-crawl → Restate journal replay → zero duplicate SearXNG/Crawl HTTP calls")
PY

ok "demo_crash.sh completed successfully"
