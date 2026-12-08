#!/bin/sh
# Installs Margin (Claude mod design) into the Herdr app's home as the mod
# `margin-mod`, beside any other Margin: its Herdr mod, layout, the Pierre
# dark colorblind theme, its keys, and the Claude Code mod it loads into the
# Claude it starts (data/margin-mod/claude-mod). Nothing goes into ~/.claude.
# Run again to update.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
home=${HERDR_APP_HOME:-$HOME/.config/herdr-app}
[ -d "$home" ] || { echo "margin-mod: no Herdr app home at $home; open Herdr once first" >&2; exit 1; }

# Copy each file only when it changed: every write under mods/ reloads the
# mod, and Claude reloads its mod when its folder changes.
put() { cmp -s "$1" "$2" 2>/dev/null || cp "$1" "$2"; }

mkdir -p "$home/mods/margin-mod" "$home/layouts" "$home/themes" \
  "$home/data/margin-mod/claude-mod/.claude-plugin" "$home/data/margin-mod/claude-mod/hooks"
for f in "$here"/mods/margin-mod/*.js "$here"/mods/margin-mod/mod.json "$here"/mods/margin-mod/margin.py; do
  put "$f" "$home/mods/margin-mod/$(basename "$f")"
done
put "$here/layouts/margin-mod.json" "$home/layouts/margin-mod.json"
put "$here/layouts/margin-mod.svg" "$home/layouts/margin-mod.svg"
put "$here/themes/pierre-dark-colorblind.json" "$home/themes/pierre-dark-colorblind.json"
put "$here/claude-mod/.claude-plugin/plugin.json" "$home/data/margin-mod/claude-mod/.claude-plugin/plugin.json"
for f in "$here"/claude-mod/hooks/*; do
  put "$f" "$home/data/margin-mod/claude-mod/hooks/$(basename "$f")"
done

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
            print(f"margin-mod: keeping your {section} {k} = {cur[k]!r} (wanted {v!r})", file=sys.stderr)
if changed:
    tmp = dst + ".margin-tmp"
    with open(tmp, "w") as f:
        json.dump(have, f, indent=2); f.write("\n")
    os.replace(tmp, dst)
EOF

if command -v herdr-app >/dev/null 2>&1; then herdr-app check "$home/mods/margin-mod"; fi
if command -v claude >/dev/null 2>&1; then
  claude plugin validate "$home/data/margin-mod/claude-mod" >/dev/null 2>&1 \
    || echo "margin-mod: claude plugin validate found problems in the Claude mod; run it for details" >&2
fi
echo "margin-mod: installed into $home"
