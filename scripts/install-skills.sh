#!/bin/bash
# Global psk skill install — symlinks skills/ into ~/.claude/skills and ~/.codex/skills.
# One flavor-neutral skills/ is linked for both claude and codex (one SKILL.md covers both).
# Only links pointing at its own source (skills/) are touched — other tools' links are left alone.
#   --list      print the install plan only (dry-run)
#   --uninstall remove the skill symlinks this repo installed

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$REPO_DIR/skills"
DRY=0
RM=0
for a in "$@"; do
    case "$a" in
        --list) DRY=1 ;;
        --uninstall) RM=1 ;;
        *) echo "unknown option: $a" >&2; exit 2 ;;
    esac
done

for flavor in claude codex; do
    DEST="$HOME/.$flavor/skills"
    echo "=== $flavor: $SRC -> $DEST ==="
    mkdir -p "$DEST"
    # 1) remove links we created whose source is gone (all of them with --uninstall)
    for link in "$DEST"/*; do
        [ -L "$link" ] || continue
        case "$(readlink "$link")" in "$SRC"/*) ;; *) continue ;; esac
        name="$(basename "$link")"
        if [ "$RM" = 1 ] || [ ! -f "$SRC/$name/SKILL.md" ]; then
            echo "removed: $flavor:$name"
            [ "$DRY" = 1 ] || rm "$link"
        fi
    done
    [ "$RM" = 1 ] && continue
    # 2) install/update
    for d in "$SRC"/*/; do
        [ -f "${d}SKILL.md" ] || continue
        name="$(basename "$d")"
        link="$DEST/$name"
        target="${d%/}"
        if [ -L "$link" ] && [ "$(readlink "$link")" = "$target" ]; then
            continue
        fi
        echo "installed: $flavor:$name -> $target"
        [ "$DRY" = 1 ] || { rm -f "$link"; ln -s "$target" "$link"; }
    done
done
