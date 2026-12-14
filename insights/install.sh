#!/usr/bin/env bash
# Install the insights for Claude Code.
#   install.sh [PROJECT_DIR]   copy memories/ into the Claude Code memory folder of PROJECT_DIR
#                              (default: current directory), i.e. ~/.claude/projects/<encoded-path>/memory/
#   install.sh --global        reference lessons-learned.md from ~/.claude/CLAUDE.md (applies to all projects)
# Existing memory files with the same name are not overwritten.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

if [ "${1:-}" = "--global" ]; then
  G="$HOME/.claude/CLAUDE.md"
  mkdir -p "$(dirname "$G")"; touch "$G"
  ref="@$HERE/lessons-learned.md"
  if grep -qF "$ref" "$G"; then
    echo "already referenced in $G"
  else
    printf '\n# Lessons for token-heavy and multi-agent work\n%s\n' "$ref" >> "$G"
    echo "added reference to $G"
  fi
  exit 0
fi

PROJECT="$(cd "${1:-.}" && pwd)"
ENC="$(echo "$PROJECT" | sed 's#[/.]#-#g')"
DEST="$HOME/.claude/projects/$ENC/memory"
mkdir -p "$DEST"
touch "$DEST/MEMORY.md"

for f in "$HERE"/memories/*.md; do
  name="$(basename "$f")"
  [ "$name" = "MEMORY.md" ] && continue
  if [ -e "$DEST/$name" ]; then
    echo "exists, not overwritten: $name"
  else
    cp "$f" "$DEST/$name"
    echo "installed: $name"
  fi
  line="$(grep -F "($name)" "$HERE/memories/MEMORY.md" || true)"
  if [ -n "$line" ] && ! grep -qF "($name)" "$DEST/MEMORY.md"; then
    echo "$line" >> "$DEST/MEMORY.md"
  fi
done
echo "memories in: $DEST"
