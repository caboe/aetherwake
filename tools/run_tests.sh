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
# Usage: tools/run_tests.sh [--with-race]
#   default      headless unit/integration suite (252 checks, ~50 s)
#   --with-race  additionally runs a full 3-lap autopilot race at normal time scale (~3 min)
WITH_RACE=0
if [ "${1:-}" = "--with-race" ]; then WITH_RACE=1; fi
echo "Reimporting assets ..."
"$GODOT_BIN" --headless --path "$ROOT" --log-file "$ROOT/artifacts/import.log" --import > /dev/null 2>&1 || true
echo "Running AETHERWAKE test suite ..."
set +e
"$GODOT_BIN" --headless --path "$ROOT" --log-file "$ROOT/artifacts/tests.log" --script res://tests/run_tests.gd 2>&1 | tee "$ROOT/artifacts/reports/tests_output.txt"
TEST_EXIT=${PIPESTATUS[0]}
set -e
echo "Test exit: $TEST_EXIT"
if [ "$WITH_RACE" = "1" ]; then
  echo "Running 3-lap autopilot race at normal time scale ..."
  set +e
  "$GODOT_BIN" --headless --path "$ROOT" --log-file "$ROOT/artifacts/reports/autopilot_race.log" -- --autopilot --auto-race --quick-start --exit-on-finish --progress 2>&1 | tee "$ROOT/artifacts/reports/autopilot_race_output.txt" | grep -E "AETHERWAKE_RESULT|SCRIPT ERROR|race started"
  RACE_EXIT=${PIPESTATUS[0]}
  set -e
  echo "Race exit: $RACE_EXIT"
  echo "Result JSON is on the AETHERWAKE_RESULT line in artifacts/reports/autopilot_race_output.txt"
  if [ "$RACE_EXIT" != "0" ]; then exit "$RACE_EXIT"; fi
fi
exit "$TEST_EXIT"
