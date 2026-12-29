#!/usr/bin/env bash
# Clone or update the latest UniXNU-sheng repository (including submodules)
# in place, preserving existing build cache directories.
set -euo pipefail

if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
  echo "usage: $0 <destination-dir> [ref]" >&2
  exit 2
fi

DEST="$1"
REF="${2:-main}"
URL="${UNIXNU_SHENG_URL:-https://github.com/UniXNU/UniXNU-sheng.git}"

case "$DEST" in
  ""|"/"|"."|"..")
    echo "refusing unsafe destination: '$DEST'" >&2
    exit 2
    ;;
esac
if [ -e "$DEST" ] && { [ ! -d "$DEST" ] || { [ -n "$(ls -A "$DEST" 2>/dev/null)" ] && [ ! -e "$DEST/.git" ]; }; }; then
  echo "refusing to replace non-checkout directory: $DEST" >&2
  exit 2
fi

mkdir -p "$(dirname "$DEST")"
DEST_ABS="$(cd "$(dirname "$DEST")" && pwd)/$(basename "$DEST")"
SCRIPT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
case "$SCRIPT_ROOT/" in
  "$DEST_ABS"/*)
    echo "refusing to replace this repository or its parent: $DEST" >&2
    exit 2
    ;;
esac
if [ -e "$DEST/.git" ]; then
  git -C "$DEST" reset --hard -q HEAD
  git -C "$DEST" clean -fdq -e out -e .cache -e build -e Build -e refer -e target
  git -C "$DEST" remote set-url origin "$URL" 2>/dev/null || git -C "$DEST" remote add origin "$URL"
  git -C "$DEST" fetch --depth 1 origin "$REF"
  git -C "$DEST" checkout -q --force --detach FETCH_HEAD
  git -C "$DEST" reset --hard -q HEAD
  git -C "$DEST" clean -fdq -e out -e .cache -e build -e Build -e refer -e target
  git -C "$DEST" submodule sync --recursive
  git -C "$DEST" submodule foreach --recursive \
    'git reset --hard -q HEAD && git clean -fdq'
  git -C "$DEST" submodule update --init --recursive --depth 1 --jobs 4
else
  mkdir -p "$DEST"
  git -C "$DEST" init -q
  git -C "$DEST" remote add origin "$URL"
  git -C "$DEST" fetch --depth 1 origin "$REF"
  git -C "$DEST" checkout -q --detach FETCH_HEAD
  git -C "$DEST" submodule update --init --recursive --depth 1 --jobs 4
fi

echo "UniXNU-sheng $URL @ $REF -> $(git -C "$DEST" rev-parse HEAD)" >&2
