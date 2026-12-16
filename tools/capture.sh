#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Find Godot: prefer explicit GODOT_BIN, then the macOS app bundle, then PATH.
if [ -z "${GODOT_BIN:-}" ]; then
  if [ -x "/Applications/Godot.app/Contents/MacOS/Godot" ]; then GODOT_BIN="/Applications/Godot.app/Contents/MacOS/Godot"; else GODOT_BIN="$(command -v godot || command -v godot4 || true)"; fi
fi
if [ -z "$GODOT_BIN" ] || [ ! -x "$GODOT_BIN" ]; then echo "Godot 4.7+ not found. Set GODOT_BIN to the Godot executable." >&2; exit 1; fi
# In the DSH sandbox $HOME may not be writable; fall back to a project-local home.
if [ -z "${HOME:-}" ] || [ ! -w "${HOME:-}" ]; then export HOME="$ROOT/.dsh_home"; mkdir -p "$HOME"; fi
mkdir -p "$ROOT/artifacts/reports" "$ROOT/artifacts/screenshots"
# Usage: tools/capture.sh [suite] [resolution]
# Suites: core, quick, spot, landmarks, aspects, title (see tests/capture_runner.gd).
SUITE="${1:-core}"
RESOLUTION="${2:-1920x1080}"
echo "Capturing suite=$SUITE at $RESOLUTION -> artifacts/screenshots/"
"$GODOT_BIN" --path "$ROOT" --resolution "$RESOLUTION" --log-file "$ROOT/artifacts/capture_${SUITE}.log" -- --capture="$SUITE"
echo "Screenshots written to $ROOT/artifacts/screenshots/"
