#!/bin/sh
set -eu

base_url="https://raw.githubusercontent.com/mpiniarski/skills/main/skills/session-recall"
target_root="${KIRO_SKILLS_DIR:-$HOME/.kiro/skills}"
target="$target_root/session-recall"

if ! command -v curl >/dev/null 2>&1; then
  printf "%s\\n" "session-recall installer requires curl" >&2
  exit 1
fi

mkdir -p "$target/scripts"
curl -fsSL "$base_url/SKILL.md" -o "$target/SKILL.md"
curl -fsSL "$base_url/README.md" -o "$target/README.md"
curl -fsSL "$base_url/scripts/recall.py" -o "$target/scripts/recall.py"
chmod 755 "$target/scripts/recall.py"
printf "Installed session-recall to %s\\n" "$target"
