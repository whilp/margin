#!/bin/sh
# Installs Margin into the Herdr app's home: the mod (with its driver and
# agent backends), its layout with its IBM Plex fonts, the Pierre dark colorblind theme and its keys,
# all under the name margin, so it never touches another mod.
# Run again to update; your own keys always win.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
home=${HERDR_APP_HOME:-$HOME/.config/herdr-app}
name=margin
[ -d "$home" ] || { echo "$name: no Herdr app home at $home; open Herdr once first" >&2; exit 1; }

mkdir -p "$home/mods/$name/fonts" "$home/layouts" "$home/themes" "$home/data/$name"
# The layout's fonts (IBM Plex Sans and Mono, SIL OFL): Herdr loads a mod's
# fonts/ at start and on the next look change. Copy only what changed.
for f in "$here"/mods/$name/fonts/*; do
  cmp -s "$f" "$home/mods/$name/fonts/${f##*/}" 2>/dev/null || cp "$f" "$home/mods/$name/fonts/"
done
# Copy to a temporary name, then move: every write under mods/ reloads the
# mod, so main.js (what Herdr loads) and mod.json land last, after what they import.
rm -f "$home"/data/$name/.install-*
for f in "$here"/mods/$name/*.js "$here"/mods/$name/*.py "$here"/mods/$name/mod.json; do
  cp "$f" "$home/data/$name/.install-$(basename "$f")"
done
for f in "$home"/data/$name/.install-*; do
  case $f in */.install-main.js|*/.install-mod.json) continue ;; esac
  mv "$f" "$home/mods/$name/${f##*/.install-}"
done
mv "$home/data/$name/.install-main.js" "$home/mods/$name/main.js"
mv "$home/data/$name/.install-mod.json" "$home/mods/$name/mod.json"
# A file the repo no longer has (a renamed backend) would still load: remove it.
for f in "$home"/mods/$name/*.js "$home"/mods/$name/*.py; do
  [ -e "$f" ] && [ ! -e "$here/mods/$name/${f##*/}" ] && rm -f "$f"
done
# The layout's notifications: quiet about the agent of a Margin tab you're in.
mkdir -p "$home/mods/$name-toast"
cp "$here/mods/$name-toast/main.js" "$home/mods/$name-toast/main.js.tmp" && mv "$home/mods/$name-toast/main.js.tmp" "$home/mods/$name-toast/main.js"
cp "$here/mods/$name-toast/mod.json" "$home/mods/$name-toast/"
cp "$here/layouts/$name.json" "$here/layouts/$name.svg" "$home/layouts/"
cp "$here/themes/pierre-dark-colorblind.json" "$home/themes/"

# Merge our key sections into the person's keys.json without replacing theirs.
python3 - "$home/keys.json" "$here/keys.json" <<'PY'
import json, os, sys
dst, src = sys.argv[1], sys.argv[2]
mine = json.load(open(src))
try:
    have = json.load(open(dst)) if os.path.exists(dst) else {}
    assert isinstance(have, dict) and all(isinstance(v, dict) for k, v in have.items() if k in mine)
except (ValueError, AssertionError):
    print(f"margin: couldn't read {dst} as plain JSON sections, so its keys are not merged; add these yourself:\n"
          + json.dumps(mine, indent=2), file=sys.stderr)
    sys.exit(0)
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
PY

if command -v herdr-app >/dev/null 2>&1; then herdr-app check "$home/mods/$name"; herdr-app check "$home/mods/$name-toast"; fi
echo "$name: installed into $home"
