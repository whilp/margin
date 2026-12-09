#!/bin/sh
# Installs Margin into the Herdr app's home: the mod (with its driver and
# agent backends), its layout with its IBM Plex fonts, the Pierre dark colorblind theme and its keys,
# all under the name margin, so it never touches another mod.
# Run again to update; your own keys always win.
# --uninstall takes it all out again, except data/margin (your folds, image
# copies, terminal history) and the theme, which other layouts may use.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
home=${HERDR_APP_HOME:-$HOME/.config/herdr-app}
name=margin
[ -d "$home" ] || { echo "$name: no Herdr app home at $home; open Herdr once first" >&2; exit 1; }

# keys MODE: merges our key sections into the person's keys.json without
# replacing theirs (MODE add), or takes out the keys that are still ours
# (MODE remove). Keys we no longer ship (RETIRED) go when they still say
# what we put there.
keys() {
python3 - "$1" "$home/keys.json" "$here/keys.json" <<'PY'
import json, os, sys
mode, dst, src = sys.argv[1:4]
mine = json.load(open(src))
RETIRED = {("layout:margin", "f2"): "terminal"}     # F2 is the agent's own screen (the pane, ⇧t), not Herdr's terminal
try:
    have = json.load(open(dst)) if os.path.exists(dst) else {}
    assert isinstance(have, dict) and all(isinstance(v, dict) for k, v in have.items() if k in mine or k in {s for s, _ in RETIRED})
except (ValueError, AssertionError):
    if mode == "add":
        print(f"margin: couldn't read {dst} as plain JSON sections, so its keys are not merged; add these yourself:\n"
              + json.dumps(mine, indent=2), file=sys.stderr)
    sys.exit(0)
changed = False
for (section, k), v in RETIRED.items():
    if have.get(section, {}).get(k) == v:
        del have[section][k]; changed = True
for section, keys in mine.items():
    cur = have.setdefault(section, {})
    for k, v in keys.items():
        if mode == "remove":
            if cur.get(k) == v:
                del cur[k]; changed = True
        elif k not in cur:
            cur[k] = v; changed = True
        elif cur[k] != v:
            print(f"margin: keeping your {section} {k} = {cur[k]!r} (wanted {v!r})", file=sys.stderr)
    if not cur:
        del have[section]
if changed:
    tmp = dst + ".margin-tmp"
    with open(tmp, "w") as f:
        json.dump(have, f, indent=2); f.write("\n")
    os.replace(tmp, dst)
PY
}

if [ "${1:-}" = "--uninstall" ]; then
  rm -rf "$home/mods/$name" "$home/mods/$name-toast"
  rm -f "$home/layouts/$name.json" "$home/layouts/$name.svg" "$home/data/$name/installed" "$home/data/$name/layout.installed"
  keys remove
  echo "$name: uninstalled from $home (kept $home/data/$name and the theme)"
  exit 0
fi

mkdir -p "$home/mods/$name/fonts" "$home/mods/$name-toast" "$home/layouts" "$home/themes" "$home/data/$name"
# put SRC DST: copies only what changed, through a temporary file outside
# mods/, then a move: every write under mods/ reloads the mod, so no file
# there is ever half written.
stage="$home/data/$name/.install-tmp"
put() {
  cmp -s "$1" "$2" 2>/dev/null && return 0
  cp "$1" "$stage" && mv "$stage" "$2"
}
rm -f "$home"/data/$name/.install-*
# The layout's fonts (IBM Plex Sans and Mono, SIL OFL): Herdr loads a mod's
# fonts/ at start and on the next look change.
for f in "$here"/mods/$name/fonts/*; do put "$f" "$home/mods/$name/fonts/${f##*/}"; done
# main.js (what Herdr loads) and mod.json land last, after what they import.
for f in "$here"/mods/$name/*.js "$here"/mods/$name/*.py; do
  [ "${f##*/}" = main.js ] || put "$f" "$home/mods/$name/${f##*/}"
done
put "$here/mods/$name/main.js" "$home/mods/$name/main.js"
put "$here/mods/$name/mod.json" "$home/mods/$name/mod.json"
# A file an earlier install put there that the repo no longer has (a
# renamed backend) would still load: remove it. Only those: a backend you
# added yourself (backend_<name>.py) stays.
manifest="$home/data/$name/installed"
if [ -f "$manifest" ]; then
  while IFS= read -r n; do
    [ -n "$n" ] && [ ! -e "$here/mods/$name/$n" ] && rm -f "$home/mods/$name/$n"
  done < "$manifest"
fi
(cd "$here/mods/$name" && ls *.js *.py fonts/*) > "$manifest.new"
cmp -s "$manifest.new" "$manifest" && rm -f "$manifest.new" || mv "$manifest.new" "$manifest"
# The layout's notifications: quiet about the agent of a Margin tab you're in.
put "$here/mods/$name-toast/main.js" "$home/mods/$name-toast/main.js"
put "$here/mods/$name-toast/mod.json" "$home/mods/$name-toast/mod.json"
# A layout you changed (it differs from the one we last put there) is kept aside, as the theme is.
layout="$home/layouts/$name.json" last="$home/data/$name/layout.installed"
if [ -e "$layout" ] && ! cmp -s "$here/layouts/$name.json" "$layout" && ! cmp -s "$layout" "$last"; then
  cp "$layout" "$layout.bak"
  echo "$name: updating $layout; your copy is in $layout.bak" >&2
fi
put "$here/layouts/$name.json" "$layout"
cmp -s "$here/layouts/$name.json" "$last" || cp "$here/layouts/$name.json" "$last"
put "$here/layouts/$name.svg" "$home/layouts/$name.svg"
# The theme lives in Herdr's shared themes folder: a copy that differs is kept aside, not lost.
theme="$home/themes/pierre-dark-colorblind.json"
if [ -e "$theme" ] && ! cmp -s "$here/themes/pierre-dark-colorblind.json" "$theme"; then
  cp "$theme" "$theme.bak"
  echo "$name: updating $theme; the copy that was there is in $theme.bak" >&2
fi
put "$here/themes/pierre-dark-colorblind.json" "$theme"

keys add

if command -v herdr-app >/dev/null 2>&1; then herdr-app check "$home/mods/$name"; herdr-app check "$home/mods/$name-toast"; fi
echo "$name: installed into $home"
