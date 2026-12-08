#!/bin/sh
# Installs Margin into the Herdr app's home: the mod (with its driver and
# agent backends), its layout, the Pierre dark colorblind theme and its keys,
# all under the name margin-headless, so it never touches another mod.
# Run again to update; your own keys always win.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
home=${HERDR_APP_HOME:-$HOME/.config/herdr-app}
name=margin-headless
[ -d "$home" ] || { echo "$name: no Herdr app home at $home; open Herdr once first" >&2; exit 1; }

mkdir -p "$home/mods/$name" "$home/layouts" "$home/themes" "$home/data/$name"
# Copy to a temporary name, then move: every write under mods/ reloads the mod.
for f in "$here"/mods/$name/*.js "$here"/mods/$name/*.py "$here"/mods/$name/mod.json; do
  cp "$f" "$home/data/$name/.install-$(basename "$f")"
done
for f in "$home"/data/$name/.install-*; do
  mv "$f" "$home/mods/$name/$(basename "$f" | sed 's/^\.install-//')"
done
cp "$here/layouts/$name.json" "$here/layouts/$name.svg" "$home/layouts/"
cp "$here/themes/pierre-dark-colorblind.json" "$home/themes/"

# Merge our key sections into the person's keys.json without replacing theirs.
python3 - "$home/keys.json" "$here/keys.json" <<'PY'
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
            print(f"margin-headless: keeping your {section} {k} = {cur[k]!r} (wanted {v!r})", file=sys.stderr)
if changed:
    tmp = dst + ".margin-tmp"
    with open(tmp, "w") as f:
        json.dump(have, f, indent=2); f.write("\n")
    os.replace(tmp, dst)
PY

if command -v herdr-app >/dev/null 2>&1; then herdr-app check "$home/mods/$name"; fi
echo "$name: installed into $home"
