#!/bin/sh
set -eu
cd "$(dirname "$0")"
# Default next to the repo (writable in CI and local clones). Override with DECK_LIVE_ZIP_OUT.
OUT="${DECK_LIVE_ZIP_OUT:-$(pwd)/deck-live.zip}"
TMP_PKG="$(mktemp -d)"
cleanup() { rm -rf "$TMP_PKG"; }
trap cleanup EXIT INT TERM

mkdir -p "$TMP_PKG/Deck Live/dist" "$TMP_PKG/Deck Live/assets"
cp dist/index.js "$TMP_PKG/Deck Live/dist/"
cp main.py gst_worker.py gst_launch_worker.py gamehelp.py plugin.json package.json README.md LICENSE STORE.md CHANGELOG.md "$TMP_PKG/Deck Live/"
cp assets/icon.png "$TMP_PKG/Deck Live/assets/"
rm -f "$OUT"
(cd "$TMP_PKG" && python3 -m zipfile -c "$OUT" "Deck Live")
echo "$OUT"
