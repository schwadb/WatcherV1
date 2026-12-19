#!/usr/bin/env bash
# Run every check the project has, in sample-data mode, against a throwaway copy of the code.
#
#   bash tools/run_checks.sh            # no PIN
#   bash tools/run_checks.sh abc12345   # the same checks with a PIN set
#
# Nothing real is touched: the code is copied to a temporary folder first, so your settings,
# keys, photos and lists are never read or changed, and no outside service is contacted.
# Needs: the Python packages (bash deploy/packages.sh), Node.js, and Playwright with Chromium
# (npm install playwright && npx playwright install chromium) for the page checks.
# Set SHOTS=/some/folder to keep the TV screenshots. Takes about ten minutes.
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
PIN="${1:-}"
PORT="${PORT:-8099}"
PY="${PYTHON:-$HERE/.venv/bin/python}"; [ -x "$PY" ] || PY="$(command -v python3)"
WORK="$(mktemp -d)"
COPY="$WORK/dashboard"
SERVER=""
cleanup() { [ -n "$SERVER" ] && kill "$SERVER" 2>/dev/null; rm -rf "$WORK"; }
trap cleanup EXIT

mkdir -p "$COPY" "$WORK/home"
for item in app static tools fixtures deploy config.example.yaml requirements.txt requirements.lock README.md; do cp -r "$HERE/$item" "$COPY/"; done
find "$COPY" -name __pycache__ -type d -prune -exec rm -rf {} +
cd "$COPY" || exit 1
failed=0
step() { echo; echo "== $1"; }

step "Parsers, settings, backups and the other offline checks"
if "$PY" tools/check_parsers.py > "$WORK/unit.log" 2>&1; then tail -1 "$WORK/unit.log"; else grep -v "^PASS" "$WORK/unit.log" | tail -40; failed=1; fi

step "Starting a test server on port $PORT (sample data${PIN:+, PIN set})"
"$PY" tools/mock_config.py "$WORK/config.yaml" || exit 1
DASHBOARD_PIN="$PIN" DASHBOARD_MOCK=1 DASHBOARD_CONFIG="$WORK/config.yaml" DASHBOARD_HOME="$WORK/home" DASHBOARD_SYSTEMCTL_FAKE="$WORK/systemctl.log" \
  "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" > "$WORK/server.log" 2>&1 &
SERVER=$!
for _ in $(seq 1 40); do curl -s --noproxy '*' -o /dev/null "http://127.0.0.1:$PORT/api/config" && break; sleep 0.5; done

step "Every data feed answers"
bash tools/smoke.sh "http://127.0.0.1:$PORT" > "$WORK/smoke.log" 2>&1; tail -1 "$WORK/smoke.log"
grep -q "smoke test passed" "$WORK/smoke.log" || { grep -v "^ok\|^skip" "$WORK/smoke.log" | tail -20; failed=1; }

export NODE_PATH="${NODE_PATH:+$NODE_PATH:}$HERE/node_modules:$HERE/../node_modules:$(npm root -g 2> /dev/null)"
if command -v node > /dev/null && node -e 'require("playwright")' 2> /dev/null; then
  step "The TV pages, one by one"
  if DASHBOARD_PIN="$PIN" node tools/check_tv_pages.mjs "http://127.0.0.1:$PORT" "${SHOTS:-$WORK/shots}" > "$WORK/tv.log" 2>&1; then tail -1 "$WORK/tv.log"; else grep -v "^PASS" "$WORK/tv.log" | tail -30; failed=1; fi
  step "The settings page and everything behind it (the long one)"
  if DASHBOARD_PIN="$PIN" node tools/check_manage.mjs "http://127.0.0.1:$PORT" > "$WORK/manage.log" 2>&1; then tail -1 "$WORK/manage.log"; else grep -v "^PASS" "$WORK/manage.log" | cut -c1-600 | tail -30; failed=1; fi
  rm -f manage.png
else
  echo; echo "Skipped the page checks: Node.js with Playwright is not installed here."
fi

step "Server log"
if grep -q "Traceback" "$WORK/server.log"; then echo "The server log has errors:"; grep -n -A12 "Traceback" "$WORK/server.log" | head -60; failed=1; else echo "no errors"; fi

echo
[ "$failed" = 0 ] && echo "ALL CHECKS PASSED" || echo "SOME CHECKS FAILED (see above)"
exit "$failed"
