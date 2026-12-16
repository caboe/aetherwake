#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
# Rebuild every generated asset from its source script. This is optional: the
# generated files are already delivered. Full rebuild takes several minutes.
# Use FAST=1 to skip preview renders (much faster).
BLENDER="${BLENDER_BIN:-/Applications/Blender.app/Contents/MacOS/Blender}"
PYTHON="${PYTHON_BIN:-/opt/anaconda3/bin/python3}"
if [ ! -x "$PYTHON" ]; then PYTHON="$(command -v python3)"; fi
FAST="${FAST:-0}"
if [ ! -x "$BLENDER" ]; then echo "Blender not found. Set BLENDER_BIN." >&2; exit 1; fi
echo "== Audio (procedural) =="
"$PYTHON" tools/audio/generate_audio.py --no-previews
echo "== Textures =="
"$PYTHON" tools/textures/generate_textures.py --no-previews
echo "== Boat (NACRE-7) =="
"$BLENDER" -b -P tools/blender/build_boat.py -- --no-render --previews none
echo "== Structures =="
if [ "$FAST" = "1" ]; then
  "$BLENDER" -b --factory-startup -P tools/blender/build_structures.py -- --skip-previews
else
  "$BLENDER" -b --factory-startup -P tools/blender/build_structures.py
fi
echo "== Terrain =="
"$BLENDER" -b --factory-startup -P tools/blender/build_terrain.py -- --mode build
echo "== Sky (Cycles HDR, then real-time tone compression) =="
if [ "$FAST" = "1" ]; then
  "$BLENDER" -b -P tools/blender/build_sky.py -- --skip-previews
else
  "$BLENDER" -b -P tools/blender/build_sky.py
fi
"$PYTHON" tools/textures/compress_sky_for_godot.py
echo "== Godot reimport =="
GODOT_BIN="${GODOT_BIN:-/Applications/Godot.app/Contents/MacOS/Godot}"
HOME="${HOME:-$ROOT/.dsh_home}" "$GODOT_BIN" --headless --path "$ROOT" --import
echo "Asset build finished."
