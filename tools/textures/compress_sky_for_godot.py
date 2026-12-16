#!/usr/bin/env python3
"""Tone-compress the Cycles HDR sky for real-time use in Godot.

The source panorama keeps physically bright sun values (peak >100 linear) that
are useful for reference but cause heavy bloom when used as a Godot sky. This
script keeps the original file and writes a game-ready copy with a soft highlight
knee: luminance above T is compressed as T + ln(1 + L - T), preserving hue.
"""
from pathlib import Path
import shutil
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "assets" / "blender" / "lir_sky_source.hdr"
GENERATED = ROOT / "assets" / "sky" / "lir_sky.hdr"
OUT = ROOT / "assets" / "sky" / "lir_sky.hdr"
KNEE = 1.35

def main():
    if not SRC.exists():
        if not GENERATED.exists():
            raise SystemExit("No source sky found")
        SRC.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(GENERATED, SRC)
        print("Backed up original sky to", SRC)
    img = cv2.imread(str(SRC), cv2.IMREAD_ANYDEPTH | cv2.IMREAD_UNCHANGED)
    if img is None:
        raise SystemExit("Could not read HDR sky")
    img = img.astype(np.float32)
    peak = img.max(axis=2)
    compressed = np.where(peak > KNEE, KNEE + np.log1p(np.maximum(peak - KNEE, 0.0)), peak)
    scale = np.where(peak > 1e-6, compressed / np.maximum(peak, 1e-6), 1.0)
    out = img * scale[..., None]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    ok = cv2.imwrite(str(OUT), out)
    if not ok:
        raise SystemExit("Could not write compressed HDR")
    check = cv2.imread(str(OUT), cv2.IMREAD_ANYDEPTH | cv2.IMREAD_UNCHANGED)
    print("source peak %.2f -> compressed peak %.2f -> written readback peak %.2f" % (float(peak.max()), float(out.max()), float(check.max())))
    print("wrote", OUT, OUT.stat().st_size, "bytes")

if __name__ == "__main__":
    main()
