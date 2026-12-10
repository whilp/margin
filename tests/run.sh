#!/bin/sh
# Runs the tests: margin.py and the driver with python3, the JS modules in Node.
# --live also runs the live tests, which start real agents (codex). They do not run by default.
set -eu
if [ "${1:-}" = "--live" ]; then export MARGIN_LIVE=1; shift; fi
here=$(cd "$(dirname "$0")/.." && pwd)
log=$(mktemp)
rc=0
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s "$here/tests" -p 'test_*.py' >"$log" 2>&1 || rc=$?
if [ "$rc" -ne 0 ]; then cat "$log"; rm -f "$log"; exit "$rc"; fi
tail -3 "$log"; rm -f "$log"
if ! command -v node >/dev/null 2>&1; then
  echo "run.sh: the JS tests need node; install Node.js" >&2
  exit 1
fi
# The JS modules are plain ES modules, so Node runs them.
out=$(cd "$here" && node --input-type=module -e "await import('./tests/doc.test.js')")
# The view itself, with Herdr's modules stood in for (tests/stubs).
view=$(cd "$here" && node --import ./tests/stubs/register.mjs tests/main.test.js 2>&1) || true
echo "$view" | grep -v '^ok ' || true
echo "$view" | grep -q '^0 failed' || { echo "run.sh: the view tests failed" >&2; exit 1; }
echo "$out" | grep -v '^[[:space:]]*$' || true
echo "$out" | grep -q '^0 failed'
