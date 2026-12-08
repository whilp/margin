#!/bin/sh
# Installs the Margin mod, its layout, the Pierre dark colorblind theme and
# its keys into the Herdr app's home. Run again to update.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
home=${HERDR_APP_HOME:-$HOME/.config/herdr-app}
[ -d "$home" ] || { echo "margin: no Herdr app home at $home; open Herdr once first" >&2; exit 1; }

mkdir -p "$home/mods/margin" "$home/layouts" "$home/themes"
cp "$here"/mods/margin/main.js "$here"/mods/margin/mod.json "$here"/mods/margin/margin.py "$home/mods/margin/"
cp "$here/layouts/margin.json" "$here/layouts/margin.svg" "$home/layouts/"
cp "$here/themes/pierre-dark-colorblind.json" "$home/themes/"

# Merge our key sections into the person's keys.json without replacing theirs.
python3 - "$home/keys.json" "$here/keys.json" <<'EOF'
import json, os, sys
dst, src = sys.argv[1], sys.argv[2]
mine = json.load(open(src))
have = json.load(open(dst)) if os.path.exists(dst) else {}
changed = False
for section, keys in mine.items():
    cur = have.setdefault(section, {})
    for k, v in keys.items():
        if k not in cur:
            cur[k] = v; changed = True
        elif cur[k] != v:
            print(f"margin: keeping your {section} {k} = {cur[k]!r} (wanted {v!r})", file=sys.stderr)
if changed:
    tmp = dst + ".margin-tmp"
    with open(tmp, "w") as f:
        json.dump(have, f, indent=2); f.write("\n")
    os.replace(tmp, dst)
EOF

if command -v herdr-app >/dev/null 2>&1; then herdr-app check "$home/mods/margin"; fi
echo "margin: installed into $home"
