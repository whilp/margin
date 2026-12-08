#!/bin/sh
# Runs the tests: margin.py and the driver with python3, the JS modules in Node (or headless Chrome).
# --live also runs the live tests, which start real agents (codex). They do not run by default.
set -eu
if [ "${1:-}" = "--live" ]; then export MARGIN_LIVE=1; shift; fi
here=$(cd "$(dirname "$0")/.." && pwd)
log=$(mktemp)
rc=0
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s "$here/tests" -p 'test_*.py' >"$log" 2>&1 || rc=$?
if [ "$rc" -ne 0 ]; then cat "$log"; rm -f "$log"; exit "$rc"; fi
tail -3 "$log"; rm -f "$log"
chrome=$(command -v google-chrome || command -v chromium || command -v chromium-browser || true)
if command -v node >/dev/null 2>&1; then
  # The JS modules are plain ES modules, so Node runs them; Chrome is the fallback.
  out=$(cd "$here" && node --input-type=module -e "await import('./tests/doc.test.js')")
  # The view itself, with Herdr's modules stood in for (tests/stubs): Node only.
  view=$(cd "$here" && node --import ./tests/stubs/register.mjs tests/main.test.js 2>&1) || true
  echo "$view" | grep -v '^ok ' || true
  echo "$view" | grep -q '^0 failed' || { echo "run.sh: the view tests failed" >&2; exit 1; }
elif [ -z "$chrome" ]; then
  echo "run.sh: the JS tests need node or Chrome; found neither" >&2
  exit 1
else
  port=$((20000 + $$ % 10000))
  python3 -m http.server -d "$here" -b 127.0.0.1 "$port" >/dev/null 2>&1 & srv=$!
  trap 'kill $srv' EXIT
  sleep 0.5
  printf '<!doctype html><body>running</body><script type="module" src="/tests/doc.test.js"></script>' > "$here/tests/index.html"
  out=$("$chrome" --headless --no-sandbox --disable-gpu --virtual-time-budget=3000 --dump-dom "http://127.0.0.1:$port/tests/index.html" 2>/dev/null \
    | sed -e 's/<[^>]*>//g' -e 's/&amp;/\&/g; s/&lt;/</g; s/&gt;/>/g; s/&quot;/"/g')
  rm -f "$here/tests/index.html"
fi
echo "$out" | grep -v '^[[:space:]]*$' || true
echo "$out" | grep -q '^0 failed'
