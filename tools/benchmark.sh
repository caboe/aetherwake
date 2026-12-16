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
# Real-renderer benchmark: 1920x1080, high quality, vsync off, ~38 s measured.
# Override resolution with: tools/benchmark.sh 2560x1080
RESOLUTION="${1:-1920x1080}"
REPORT_REL="res://artifacts/reports/benchmark.json"
echo "Benchmarking $RESOLUTION (Forward+, high quality, vsync disabled) ..."
"$GODOT_BIN" --path "$ROOT" --resolution "$RESOLUTION" --disable-vsync --log-file "$ROOT/artifacts/benchmark.log" -- --benchmark --report="$REPORT_REL"
echo "Report: $ROOT/artifacts/reports/benchmark.json"
