#!/bin/sh
# Runs the tests: margin.py and the driver with python3, the JS modules in headless Chrome.
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s "$here/tests" -p 'test_*.py' 2>&1 | tail -3
chrome=$(command -v google-chrome || command -v chromium || command -v chromium-browser)
port=$((20000 + $$ % 10000))
python3 -m http.server -d "$here" -b 127.0.0.1 "$port" >/dev/null 2>&1 & srv=$!
trap 'kill $srv' EXIT
sleep 0.5
printf '<!doctype html><body>running</body><script type="module" src="/tests/doc.test.js"></script>' > "$here/tests/index.html"
out=$("$chrome" --headless --no-sandbox --disable-gpu --virtual-time-budget=3000 --dump-dom "http://127.0.0.1:$port/tests/index.html" 2>/dev/null \
  | sed -e 's/<[^>]*>//g' -e 's/&amp;/\&/g; s/&lt;/</g; s/&gt;/>/g; s/&quot;/"/g')
rm -f "$here/tests/index.html"
echo "$out" | grep -v '^\s*$'
echo "$out" | grep -q '^0 failed' 
