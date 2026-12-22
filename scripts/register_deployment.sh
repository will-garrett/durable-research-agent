#!/usr/bin/env bash
set -euo pipefail

ADMIN="${DRA_RESTATE_ADMIN:-http://127.0.0.1:9070}"
WORKER="${DRA_WORKER_URL:-http://127.0.0.1:9080}"

echo "Registering Restate deployment: $WORKER via $ADMIN"

# Wait until the worker accepts connections (HTTP/2 h2c via curl --http1.1 may 404; TCP is enough).
for i in $(seq 1 60); do
  if curl -sS -o /dev/null --http1.1 "$WORKER/" >/dev/null 2>&1; then
    break
  fi
  # Even a connection-refused means keep waiting; any HTTP response means listen is up.
  code=$(curl -sS -o /dev/null -w "%{http_code}" --http1.1 "$WORKER/" 2>/dev/null || echo "000")
  if [[ "$code" != "000" ]]; then
    break
  fi
  sleep 0.25
done

code=$(curl -sS -o /tmp/restate-deploy.json -w "%{http_code}" \
  -X POST "$ADMIN/deployments" \
  -H "content-type: application/json" \
  -d "{\"uri\":\"$WORKER\"}" || true)

echo "deploy HTTP $code"
cat /tmp/restate-deploy.json 2>/dev/null || true
echo

if [[ "$code" == "200" || "$code" == "201" || "$code" == "409" ]]; then
  exit 0
fi

# Force re-register (worker restart with same URI)
curl -sS -X PUT "$ADMIN/deployments" \
  -H "content-type: application/json" \
  -d "{\"uri\":\"$WORKER\",\"force\":true}" 2>/dev/null \
  || curl -sS -X POST "$ADMIN/deployments" \
    -H "content-type: application/json" \
    -d "{\"uri\":\"$WORKER\",\"force\":true}" || true
echo
