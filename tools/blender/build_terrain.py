#!/usr/bin/env python3
"""AETHERWAKE - Terrain- und Natur-Kit (Arbeitspaket 6.2 aus docs/ASSET_SPEC.md).

Erzeugt alle Terrain-, Fels-, Insel- und Flora-Assets prozedural mit Blender 5.2
(headless) bzw. validiert die exportierten GLBs.

Aufrufe:
  Blender -b -P tools/blender/build_terrain.py -- --mode build
      baut alle Assets, exportiert GLBs nach assets/models/terrain/, speichert
      assets/blender/terrain_kit.blend und artifacts/asset_previews/terrain_build_report.json
  Blender -b -P tools/blender/build_terrain.py -- --mode preview [--only terrain_rocks_lineup ...]
      rendert die Vorschauen aus den *exportierten* GLBs (Cycles) nach artifacts/asset_previews/
  Blender -b -P tools/blender/build_terrain.py -- --mode all
      build + preview in einem Lauf
  /opt/anaconda3/bin/python3 tools/blender/build_terrain.py --mode validate
      prueft alle GLBs (Dreiecke, Materialien, Bounds, Tiefenproben, Kollisionen)
  /opt/anaconda3/bin/python3 tools/blender/build_terrain.py --mode map
      erzeugt die bathymetrische Karte terrain_seabed_map.png (PIL)
  /opt/anaconda3/bin/python3 tools/blender/build_terrain.py --mode label
      beschriftet die Lineup-Vorschauen (PIL)

Koordinatensystem: Godot (x, y, z) = Blender (x, z, -y).
Der Seeboden und die Inseln werden in Godot-Koordinaten entworfen und beim
Mesh-Aufbau nach Blender (x, -z_godot, y) abgebildet. Felsen, Rippenbogen und
Flora werden direkt in Blender-Koordinaten (X/Y horizontal, +Z oben) gebaut;
der glTF-Export (Y-up) macht daraus Godot +Y oben.
"""

import argparse
import json
import math
import os
import struct
import sys

import numpy as np

# ----------------------------------------------------------------------------
# Pfade und globale Konstanten
# ----------------------------------------------------------------------------
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(SCRIPT_DIR))
MODELS_DIR = os.path.join(ROOT, "assets", "models", "terrain")
BLEND_DIR = os.path.join(ROOT, "assets", "blender")
PREVIEW_DIR = os.path.join(ROOT, "artifacts", "asset_previews")
TMP_RENDER_DIR = "/tmp/aetherwake_terrain_raw"

TERRAIN_MATERIALS = [
    "Rock_Strata", "Rock_Glow", "Seabed_Sand", "Coral_Body", "Coral_Emit", "Kelp",
]

# Palette (docs/ASSET_SPEC.md Abschnitt 3)
HEX = {
    "pearl": "#D9D8D1", "graphite": "#1B2228", "deep_teal": "#0C5963",
    "lagoon": "#57D8CF", "rose_dark": "#6A3730", "rose": "#B86F5F",
    "rose_light": "#E0A58F", "sun": "#FFE0B5", "sky": "#77C8D6",
    "cyan": "#36F2FF", "violet": "#A653C8", "coral": "#EE7F5E",
    "kelp": "#2F7F54", "sand": "#CDBBA0", "deep_indigo": "#1B2450",
}

# Sonnenrichtung gemaess Spec (Godot und Blender)
SUN_DIR_GODOT = np.array([-0.58, 0.30, 0.42], dtype=float)
SUN_DIR_GODOT /= np.linalg.norm(SUN_DIR_GODOT)
SUN_DIR_BLENDER = np.array([SUN_DIR_GODOT[0], -SUN_DIR_GODOT[2], SUN_DIR_GODOT[1]], dtype=float)

# Seeboden-Konstanten (Godot-Koordinaten, Meter)
SEABED_MIN_X, SEABED_MAX_X = -520.0, 520.0
SEABED_MIN_Z, SEABED_MAX_Z = -470.0, 430.0
SEABED_BASE_Y = -14.0
SHAFT_CENTER = (55.0, -275.0)      # Godot (x, z)
SHAFT_RIM_R = 55.0
SHAFT_FLOOR_R = 28.0
SHAFT_FLOOR_Y = -130.0
TRENCH_CENTER = (270.0, -165.0)
TRENCH_R = 45.0
TRENCH_FLOOR_Y = -40.0
SHELF_CENTER = (95.0, -215.0)
SHELF_R = 80.0


# ============================================================================
# 1. Mathematik- und Noise-Helfer (numpy, deterministisch)
# ============================================================================

def _srgb_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hex_rgba(hexstr, alpha=1.0):
    """sRGB-Hex -> linearer RGBA-Tupel fuer Blender."""
    h = hexstr.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    return (_srgb_to_linear(r), _srgb_to_linear(g), _srgb_to_linear(b), alpha)


def hex_rgb(hexstr):
    return hex_rgba(hexstr)[:3]


def smoothstep(e0, e1, x):
    t = np.clip((np.asarray(x, dtype=float) - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def lerp(a, b, t):
    return a + (b - a) * t


def _hash_u32(ix, iy, seed):
    ix = np.asarray(ix, dtype=np.int64) & 0xFFFFFFFF
    iy = np.asarray(iy, dtype=np.int64) & 0xFFFFFFFF
    s = np.asarray(seed, dtype=np.int64) & 0xFFFFFFFF
    n = (ix * 374761393 + iy * 668265263) & 0xFFFFFFFF
    n = (n + s * 1442695041) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    n = (n ^ (n >> 16)) & 0xFFFFFFFF
    return n.astype(np.float64) / 4294967296.0


def _hash3_u32(ix, iy, iz, seed):
    ix = np.asarray(ix, dtype=np.int64) & 0xFFFFFFFF
    iy = np.asarray(iy, dtype=np.int64) & 0xFFFFFFFF
    iz = np.asarray(iz, dtype=np.int64) & 0xFFFFFFFF
    s = np.asarray(seed, dtype=np.int64) & 0xFFFFFFFF
    n = (ix * 374761393 + iy * 668265263) & 0xFFFFFFFF
    n = (n + iz * 2147483647) & 0xFFFFFFFF
    n = (n + s * 1442695041) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    n = (n ^ (n >> 16)) & 0xFFFFFFFF
    return n.astype(np.float64) / 4294967296.0


def hash1(i, seed=0):
    """Deterministischer Hash einer (Integer-)Folge -> [0,1)."""
    return float(_hash_u32(np.asarray(i, dtype=np.int64), np.full(np.shape(i), 7, dtype=np.int64), seed))


def vnoise2(x, y, seed=0):
    """Value-Noise 2D, Ausgabe [0,1], quintische Interpolation."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    ix = np.floor(x)
    iy = np.floor(y)
    fx = x - ix
    fy = y - iy
    ix = ix.astype(np.int64)
    iy = iy.astype(np.int64)
    ux = fx * fx * fx * (fx * (fx * 6.0 - 15.0) + 10.0)
    uy = fy * fy * fy * (fy * (fy * 6.0 - 15.0) + 10.0)
    a = _hash_u32(ix, iy, seed)
    b = _hash_u32(ix + 1, iy, seed)
    c = _hash_u32(ix, iy + 1, seed)
    d = _hash_u32(ix + 1, iy + 1, seed)
    top = a + (b - a) * ux
    bot = c + (d - c) * ux
    return top + (bot - top) * uy


def vnoise3(x, y, z, seed=0):
    """Value-Noise 3D, Ausgabe [0,1]."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    z = np.asarray(z, dtype=np.float64)
    ix = np.floor(x); iy = np.floor(y); iz = np.floor(z)
    fx = x - ix; fy = y - iy; fz = z - iz
    ix = ix.astype(np.int64); iy = iy.astype(np.int64); iz = iz.astype(np.int64)
    ux = fx * fx * fx * (fx * (fx * 6.0 - 15.0) + 10.0)
    uy = fy * fy * fy * (fy * (fy * 6.0 - 15.0) + 10.0)
    uz = fz * fz * fz * (fz * (fz * 6.0 - 15.0) + 10.0)

    def hh(dx, dy, dz):
        return _hash3_u32(ix + dx, iy + dy, iz + dz, seed)

    c000 = hh(0, 0, 0); c100 = hh(1, 0, 0); c010 = hh(0, 1, 0); c110 = hh(1, 1, 0)
    c001 = hh(0, 0, 1); c101 = hh(1, 0, 1); c011 = hh(0, 1, 1); c111 = hh(1, 1, 1)
    x00 = c000 + (c100 - c000) * ux
    x10 = c010 + (c110 - c010) * ux
    x01 = c001 + (c101 - c001) * ux
    x11 = c011 + (c111 - c011) * ux
    y0 = x00 + (x10 - x00) * uy
    y1 = x01 + (x11 - x01) * uy
    return y0 + (y1 - y0) * uz


def fbm2(x, y, seed=0, octaves=4, lac=2.03, gain=0.5):
    """Fraktales Rauschen 2D, Ausgabe ca. [-1, 1]."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    s = np.zeros(np.broadcast(x, y).shape)
    amp = 1.0
    norm = 0.0
    for o in range(octaves):
        s = s + amp * (vnoise2(x, y, seed + o * 131) * 2.0 - 1.0)
        norm += amp
        x = x * lac + 13.7
        y = y * lac + 7.3
        amp *= gain
    return s / norm


def fbm3(x, y, z, seed=0, octaves=4, lac=2.03, gain=0.5):
    """Fraktales Rauschen 3D, Ausgabe ca. [-1, 1]."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    z = np.asarray(z, dtype=np.float64)
    shape = np.broadcast(x, y, z).shape
    s = np.zeros(shape)
    amp = 1.0
    norm = 0.0
    for o in range(octaves):
        s = s + amp * (vnoise3(x, y, z, seed + o * 131) * 2.0 - 1.0)
        norm += amp
        x = x * lac + 13.7
        y = y * lac + 7.3
        z = z * lac + 5.1
        amp *= gain
    return s / norm


def ridged2(x, y, seed=0, octaves=3, lac=2.07, gain=0.5, sharp=1.6):
    """Ridged Multifractal (scharfe Grate), Ausgabe ca. [0, 1]."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    s = np.zeros(np.broadcast(x, y).shape)
    amp = 1.0
    norm = 0.0
    for o in range(octaves):
        v = vnoise2(x, y, seed + o * 73)
        r = 1.0 - np.abs(2.0 * v - 1.0)
        s = s + amp * (np.clip(r, 0.0, 1.0) ** sharp)
        norm += amp
        x = x * lac + 5.9
        y = y * lac + 11.3
        amp *= gain
    return s / norm


def pchip(xs, ys, x):
    """Shape-preserving kubische Interpolation (Fritsch-Carlson), vektorisiert."""
    xs = np.asarray(xs, dtype=np.float64)
    ys = np.asarray(ys, dtype=np.float64)
    x = np.asarray(x, dtype=np.float64)
    n = len(xs)
    h = np.diff(xs)
    d = np.diff(ys) / h
    m = np.zeros(n)
    if n == 2:
        m[:] = d[0]
    else:
        for i in range(1, n - 1):
            if d[i - 1] * d[i] > 0.0:
                w1 = 2.0 * h[i] + h[i - 1]
                w2 = h[i] + 2.0 * h[i - 1]
                m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])
        m[0] = d[0]
        m[-1] = d[-1]
    xc = np.clip(x, xs[0], xs[-1])
    idx = np.clip(np.searchsorted(xs, xc, side="right") - 1, 0, n - 2)
    hh = h[idx]
    t = (xc - xs[idx]) / hh
    t2 = t * t
    t3 = t2 * t
    h00 = 2.0 * t3 - 3.0 * t2 + 1.0
    h10 = t3 - 2.0 * t2 + t
    h01 = -2.0 * t3 + 3.0 * t2
    h11 = t3 - t2
    return h00 * ys[idx] + h10 * hh * m[idx] + h01 * ys[idx + 1] + h11 * hh * m[idx + 1]


def angdiff(a, b):
    """Kuerzester Winkelabstand a-b in [-pi, pi]."""
    return (np.asarray(a) - np.asarray(b) + np.pi) % (2.0 * np.pi) - np.pi


# ============================================================================
# 2. MeshBuilder: leichte Geometrie-Sammlung vor dem Blender-Import
# ============================================================================

class MeshBuilder:
    """Sammelt Vertices (Blender-Koordinaten), UVs, Faces und Materialnamen."""

    def __init__(self):
        self.verts = []
        self.uvs = []
        self.faces = []
        self.face_mats = []

    def add_vert(self, p, uv=(0.0, 0.0)):
        self.verts.append((float(p[0]), float(p[1]), float(p[2])))
        self.uvs.append((float(uv[0]), float(uv[1])))
        return len(self.verts) - 1

    def add_face(self, idx, mat):
        self.faces.append(tuple(int(i) for i in idx))
        self.face_mats.append(mat)

    def merge(self, other):
        o = len(self.verts)
        self.verts.extend(other.verts)
        self.uvs.extend(other.uvs)
        self.faces.extend(tuple(i + o for i in f) for f in other.faces)
        self.face_mats.extend(other.face_mats)

    def tri_count(self):
        return sum(len(f) - 2 for f in self.faces)

    def bounds(self):
        """Bounds in Godot-Koordinaten: (x, y, z) = (bx, bz, -by)."""
        v = np.asarray(self.verts, dtype=float)
        gx = v[:, 0]
        gy = v[:, 2]
        gz = -v[:, 1]
        return {
            "min": [float(gx.min()), float(gy.min()), float(gz.min())],
            "max": [float(gx.max()), float(gy.max()), float(gz.max())],
        }

    def material_counts(self):
        out = {}
        for f, m in zip(self.faces, self.face_mats):
            out[m] = out.get(m, 0) + (len(f) - 2)
        return out


def g2b(gx, gy, gz):
    """Godot-Koordinaten -> Blender-Koordinaten."""
    return (float(gx), float(-gz), float(gy))


def b2g(bx, by, bz):
    """Blender-Koordinaten -> Godot-Koordinaten."""
    return (float(bx), float(bz), float(-by))


# ============================================================================
# 3. Felsen: prozedurale Schicht-Lofts (Spitzen, Sea Stacks, Shards)
# ============================================================================

def _ridge(a, h, w, p=0.68, tw=0.0, j=0.05, z0=-0.06, z1=1.06, sign=1.0, taper=0.0,
           layer_mod=0.30, wob=0.06, wob_f=0.10, wob_ph=0.0, ramp=0.12):
    """Definition einer Grat-/Rinnen-Funktion fuer den radialen Querschnitt.

    a: Winkel (rad, im Grundrahmen bei t=0), h: Hoehe (Anteil des Radius),
    w: Halbbreite (rad), p: Schaerfe (<1 = scharfer Grat, >1 = runde Rinne),
    tw: Verwindung ueber die Hoehe (rad), j: lateraler Versatz pro Schicht,
    z0/z1: Lebensbereich als Anteil der Gesamthoehe, sign: +1 Grat / -1 Rinne.
    """
    return dict(a=a, h=h, w=w, p=p, tw=tw, j=j, z0=z0, z1=z1, sign=sign, taper=taper,
                layer_mod=layer_mod, wob=wob, wob_f=wob_f, wob_ph=wob_ph, ramp=ramp)


def build_rock_piece(spec, seed):
    """Baut ein vertikales Fels-Stueck (geschlossener Loft) als MeshBuilder.

    Radiale Huellkurve (prof) * Winkelprofil (Grate/Rinnen, Schichtversatz,
    Rauschen) * Schicht-Ledger; optional mit Leuchtadern (Rock_Glow).
    """
    z_bot = float(spec["z_bot"])
    z_top = float(spec["z_top"])
    nz = int(spec["nz"])
    nth = int(spec["nth"])
    zs = np.linspace(z_bot, z_top, nz)
    T = ((zs - z_bot) / (z_top - z_bot))[:, None]            # (nz, 1)
    Z = zs[:, None]
    th = np.linspace(0.0, 2.0 * np.pi, nth, endpoint=False)[None, :]  # (1, nth)
    dth = 2.0 * np.pi / nth

    Rz = np.maximum(pchip(spec["prof_z"], spec["prof_r"], zs), 0.015)[:, None]
    center = spec.get("center", (0.0, 0.0))
    lean = spec.get("lean") or [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)]
    lt = np.array([p[0] for p in lean], dtype=float)
    lx = np.array([p[1] for p in lean], dtype=float)
    ly = np.array([p[2] for p in lean], dtype=float)
    cx = (pchip(lt, lx, zs) + center[0])[:, None]
    cy = (pchip(lt, ly, zs) + center[1])[:, None]
    twist = float(spec.get("twist", 0.0))
    th_base = th - twist * T

    # --- geschichtete Ledges (schief einfallende Schichtbaenke)
    st = spec.get("strata") or {}
    layer_h = float(st.get("layer_h", 2.6))
    amp = float(st.get("amp", 0.11))
    q = (Z + st.get("tilt1", 1.2) * np.sin(th + st.get("ph1", 0.0))
         + st.get("tilt2", 0.5) * np.sin(2.0 * th + st.get("ph2", 1.3))
         + st.get("tilt3", 0.0) * np.sin(3.0 * th + st.get("ph3", 0.4))) / layer_h
    q = q + float(st.get("wob", 0.0)) * np.sin(
        Z * float(st.get("wob_f", 0.23)) + float(st.get("wob_ph", 0.0))
        + 0.7 * np.sin(th + float(st.get("wob_ph2", 0.0))))
    q = q + st.get("phase", 0.0) + seed * 0.137
    layer = np.floor(q)
    f = q - layer
    ladd = np.zeros_like(layer, dtype=np.int64) + 13
    lid = _hash_u32(layer.astype(np.int64), ladd, seed * 31 + 7)
    lid_n = _hash_u32((layer + 1).astype(np.int64), ladd, seed * 31 + 7)
    lid2 = _hash_u32(layer.astype(np.int64), ladd + 16, seed * 17 + 3)
    fe = smoothstep(st.get("ramp0", 0.70), 1.0, f)
    # Schichtversatz zusaetzlich pro Winkel unterschiedlich: keine geschlossenen
    # Ringe, sondern gebrochene Baenke/Blöcke, die ueber den Umfang variieren.
    li = layer.astype(np.int64)

    def _lay_pat(lay):
        return fbm3(np.cos(th) * 1.55 + 7.0, np.sin(th) * 1.55 + 3.0,
                    (lay + 0.5) * 1.65, seed * 7 + 55, octaves=2)

    pat_c = _lay_pat(li)
    pat_n = _lay_pat(li + 1)
    off_c = 0.62 * (lid - 0.5) * 2.0 + 0.75 * pat_c
    off_n = 0.62 * (lid_n - 0.5) * 2.0 + 0.75 * pat_n
    ledge = amp * (off_c + (off_n - off_c) * fe)
    base_A = 1.0 + ledge
    # Optional facettierter Querschnitt (scharfe Kristallkanten, flache Seiten)
    fac = spec.get("facet")
    if fac:
        m = int(fac.get("m", 6))
        ph = float(fac.get("phase", 0.0))
        u = (th_base + ph) * m / (2.0 * np.pi)
        kk = np.floor(u)
        dc = u - kk
        poly = 1.0 / np.cos((dc - 0.5) * (2.0 * np.pi / m))
        cvar = _hash_u32(kk.astype(np.int64), np.full(kk.shape, 17, dtype=np.int64), seed * 13 + 5)
        poly = poly * (1.0 + float(fac.get("corner_jitter", 0.14)) * (cvar - 0.5) * 2.0)
        base_A = base_A * poly
    A = base_A

    # --- grossflaechige Winkel-Loben
    ns = spec.get("noise") or {}
    A = A + ns.get("ang_amp", 0.10) * fbm3(np.cos(th) * 0.85, np.sin(th) * 0.85 + 3.0,
                                           Z * 0.05, seed + 101, octaves=2)

    # --- Grate und Rinnen
    for rd in spec.get("ridges", []):
        env = smoothstep(rd["z0"], rd["z0"] + rd["ramp"], T) * (1.0 - smoothstep(rd["z1"] - rd["ramp"], rd["z1"], T))
        th_eff = th_base + rd["j"] * (lid2 - 0.5) * 2.0
        ang = rd["a"] + rd["tw"] * T + rd["wob"] * np.sin(Z * rd["wob_f"] + rd["wob_ph"])
        hmod = 1.0 - rd["layer_mod"] + 2.0 * rd["layer_mod"] * lid2
        hk = rd["h"] * hmod * env
        if rd["taper"] != 0.0:
            hk = hk * (1.0 - rd["taper"] * f)
        c = np.clip(1.0 - np.abs(angdiff(th_eff, ang)) / rd["w"], 0.0, 1.0) ** rd["p"]
        A = A + rd["sign"] * hk * c

    # --- radiales Rauschen (grob + kleinteilig)
    rn = 1.0 + ns.get("amp", 0.055) * fbm3(np.cos(th) * 1.8 + 5.0, np.sin(th) * 1.8 + 9.0,
                                           Z * ns.get("zf", 0.22), seed + 23, octaves=3)
    rn = rn + ns.get("crag", 0.035) * fbm3(np.cos(th) * 3.4, np.sin(th) * 3.4,
                                           Z * 0.62, seed + 41, octaves=2)
    R = Rz * np.maximum(A, 0.22) * np.maximum(rn, 0.45)
    X = cx + R * np.cos(th)
    Y = cy + R * np.sin(th)

    # --- Hauptkoerper (alles Rock_Strata; Adern kommen als schmale Ribbons dazu)
    mb = MeshBuilder()
    mat_main = spec.get("mat", "Rock_Strata")
    mat_glow = spec.get("mat_glow", "Rock_Glow")
    uv_scale = float(spec.get("uv_scale", 8.0))
    circ = 2.0 * np.pi * float(np.mean(Rz))
    for i in range(nz):
        z = float(zs[i])
        for j in range(nth):
            mb.add_vert((X[i, j], Y[i, j], z), (j / nth * (circ / uv_scale), z / uv_scale))
    idx = np.arange(nz * nth).reshape(nz, nth)
    for i in range(nz - 1):
        for j in range(nth):
            j2 = (j + 1) % nth
            face = (int(idx[i, j]), int(idx[i, j2]), int(idx[i + 1, j2]), int(idx[i + 1, j]))
            mb.add_face(face, mat_main)
    # Bodenkappe
    cb = mb.add_vert((cx[0, 0], cy[0, 0], z_bot - 0.35), (0.5 * circ / uv_scale, (z_bot - 0.35) / uv_scale))
    for j in range(nth):
        j2 = (j + 1) % nth
        mb.add_face((cb, int(idx[0, j2]), int(idx[0, j])), mat_main)
    # Spitze (Apex)
    ap = spec.get("apex", {})
    ax = float(cx[-1, 0]) + ap.get("dx", 0.0)
    ay = float(cy[-1, 0]) + ap.get("dy", 0.0)
    az = z_top + ap.get("dz", 0.0)
    ia = mb.add_vert((ax, ay, az), (0.5 * circ / uv_scale, az / uv_scale))
    for j in range(nth):
        j2 = (j + 1) % nth
        mb.add_face((int(idx[-1, j]), int(idx[-1, j2]), ia), mat_main)

    # --- Leuchtadern: schmale, leicht abgehobene Ribbons auf der Oberflaeche
    def surface_at(zq, thq):
        zq = np.atleast_1d(np.asarray(zq, dtype=float))
        thq = np.atleast_1d(np.asarray(thq, dtype=float))
        zq, thq = np.broadcast_arrays(zq, thq)
        fi = np.clip(np.searchsorted(zs, zq, side="right") - 1, 0, nz - 2)
        fz = np.clip((zq - zs[fi]) / (zs[fi + 1] - zs[fi]), 0.0, 1.0)
        jf = (thq % (2.0 * np.pi)) / dth
        j0 = (np.floor(jf).astype(int)) % nth
        j1 = (j0 + 1) % nth
        fj = jf - np.floor(jf)

        def bil(arr):
            return ((arr[fi, j0] * (1 - fj) + arr[fi, j1] * fj) * (1 - fz)
                    + (arr[fi + 1, j0] * (1 - fj) + arr[fi + 1, j1] * fj) * fz)

        return np.stack([bil(X), bil(Y), zq], axis=-1)

    def center_at(zq):
        cxx = pchip(lt, lx, zq) + center[0]
        cyy = pchip(lt, ly, zq) + center[1]
        return np.stack([cxx, cyy, np.zeros_like(cxx)], axis=-1)

    st_v = spec.get("strata") or {}
    lh = float(st_v.get("layer_h", 2.6))
    for v in spec.get("veins", []):
        kind = v.get("kind", "vertical")
        vtag = int(abs(v.get("a", 0.0)) * 100.0) + int(abs(v.get("z", 0.0)) * 10.0)
        if kind == "vertical":
            z0, z1 = float(v["z0"]), float(v["z1"])
            nseg = max(8, int(round((z1 - z0) / 0.55)))
            zl = np.linspace(z0, z1, nseg + 1)
            tl = (zl - z_bot) / (z_top - z_bot)
            aw = v["a"] + twist * tl + v.get("wob", 0.16) * np.sin(zl * v.get("wob_f", 0.2) + v.get("wob_ph", 0.0))
            P = surface_at(zl, aw)
            cc = center_at(zl)
            rad = P[:, :2] - cc[:, :2]
            rad /= np.maximum(np.linalg.norm(rad, axis=1, keepdims=True), 1e-6)
            T3 = np.stack([-rad[:, 1], rad[:, 0], np.zeros(len(rad))], axis=-1)
            dP = np.gradient(P, zl, axis=0)
            N3 = np.cross(T3, dP)
            N3 /= np.maximum(np.linalg.norm(N3, axis=1, keepdims=True), 1e-6)
            s = np.linspace(0.0, 1.0, nseg + 1)
            hw = 0.5 * float(v.get("width", 0.40)) * (0.22 + 0.78 * np.sin(np.clip(s, 0, 1) * np.pi) ** 0.42)
            Lp = P - T3 * hw[:, None] + N3 * 0.11
            Rp = P + T3 * hw[:, None] + N3 * 0.11
            brk = _hash_u32(np.arange(nseg).astype(np.int64), np.full(nseg, 5, dtype=np.int64), seed * 3 + 301 + vtag)
            for k in range(nseg):
                if v.get("broken", True) and brk[k] < 0.11:
                    continue
                a0 = mb.add_vert(Lp[k], (0.0, tl[k] * 0.6))
                a1 = mb.add_vert(Rp[k], (0.5, tl[k] * 0.6))
                b0 = mb.add_vert(Lp[k + 1], (0.0, tl[k + 1] * 0.6))
                b1 = mb.add_vert(Rp[k + 1], (0.5, tl[k + 1] * 0.6))
                mb.add_face((a0, a1, b1, b0), mat_glow)
        elif kind == "band":
            a_lo, a_hi = v["a"] - v["arc"], v["a"] + v["arc"]
            nseg = max(10, int(round((a_hi - a_lo) / (dth * 0.5))))
            thl = np.linspace(a_lo, a_hi, nseg + 1)
            zref = float(v["z"])
            ph = float(st_v.get("phase", 0.0)) + seed * 0.137
            kk = np.round((zref - z_bot) / lh + ph)
            wob_s = float(st_v.get("wob", 0.0)) * np.sin(
                zref * float(st_v.get("wob_f", 0.23)) + float(st_v.get("wob_ph", 0.0))
                + 0.7 * np.sin(thl + float(st_v.get("wob_ph2", 0.0))))
            zs_w = (lh * (kk - ph - wob_s)
                    - float(st_v.get("tilt1", 1.2)) * np.sin(thl + float(st_v.get("ph1", 0.0)))
                    - float(st_v.get("tilt2", 0.5)) * np.sin(2.0 * thl + float(st_v.get("ph2", 1.3)))
                    - float(st_v.get("tilt3", 0.0)) * np.sin(3.0 * thl + float(st_v.get("ph3", 0.4))))
            zs_w = np.clip(zs_w, z_bot + 0.5, z_top - 0.6)
            P = surface_at(zs_w, thl)
            cc = center_at(zs_w)
            rad = P[:, :2] - cc[:, :2]
            rad /= np.maximum(np.linalg.norm(rad, axis=1, keepdims=True), 1e-6)
            Nrad = np.stack([rad[:, 0], rad[:, 1], np.zeros(len(rad))], axis=-1)
            Tth = np.gradient(P, thl, axis=0)
            Wv = np.cross(Nrad, Tth)
            Wv /= np.maximum(np.linalg.norm(Wv, axis=1, keepdims=True), 1e-6)
            s = np.linspace(0.0, 1.0, nseg + 1)
            hw = 0.5 * float(v.get("thick", 0.42)) * (0.22 + 0.78 * np.sin(np.clip(s, 0, 1) * np.pi) ** 0.42)
            Lp = P - Wv * hw[:, None] + Nrad * 0.11
            Rp = P + Wv * hw[:, None] + Nrad * 0.11
            brk = _hash_u32(np.arange(nseg).astype(np.int64), np.full(nseg, 11, dtype=np.int64), seed * 3 + 401 + vtag)
            for k in range(nseg):
                if v.get("broken", True) and brk[k] < 0.13:
                    continue
                a0 = mb.add_vert(Lp[k], (0.0, 0.2))
                a1 = mb.add_vert(Rp[k], (0.5, 0.2))
                b0 = mb.add_vert(Lp[k + 1], (0.0, 0.25))
                b1 = mb.add_vert(Rp[k + 1], (0.5, 0.25))
                mb.add_face((a0, b0, b1, a1), mat_glow)
    return mb


def Zc_of(Tc, z_bot, z_top):
    return z_bot + Tc * (z_top - z_bot)


def build_shard(base, tip, r0, seed, nth=12, nz=14, flatten=0.72, ribs=3, rib_amp=0.30,
                twist=1.2, bend=(0.0, 0.0, 0.0), mat="Rock_Strata", vein=None,
                uv_scale=8.0, body_bulge=0.20, jag=0.0):
    """Geschlossener, spitzer Fels-Splitter (Blade/Shard) von base nach tip."""
    base = np.asarray(base, dtype=float)
    tip = np.asarray(tip, dtype=float)
    D = tip - base
    L = float(np.linalg.norm(D))
    Dn = D / L
    ref = np.array([0.0, 0.0, 1.0]) if abs(Dn[2]) < 0.92 else np.array([1.0, 0.0, 0.0])
    U = np.cross(ref, Dn)
    U /= np.linalg.norm(U)
    V = np.cross(Dn, U)
    bend = np.asarray(bend, dtype=float)
    t = np.linspace(0.0, 1.0, nz)[:, None]
    T = t
    th = np.linspace(0.0, 2.0 * np.pi, nth, endpoint=False)[None, :]
    dth = 2.0 * np.pi / nth
    # Achse
    C = base[None, None, :] + Dn[None, None, :] * (L * T)[:, :, None] + bend[None, None, :] * (4.0 * T * (1.0 - T))[:, :, None]
    # Radiusverlauf: breite Basis, spitz zulaufend, leichte Schulter
    rprof = r0 * (1.0 - T) ** 0.66 * (1.0 + body_bulge * np.exp(-((T - 0.30) / 0.22) ** 2))
    rprof = np.maximum(rprof, 0.025 * r0)
    # Winkelprofil: Rippen + Rauschen
    tht = th - twist * T
    A = np.ones((nz, nth)) + 0.10 * fbm3(np.cos(th) * 1.5, np.sin(th) * 1.5, T * 2.5, seed + 5, octaves=2)
    for k in range(ribs):
        a_k = 2.0 * np.pi * k / ribs + 0.35 + 0.21 * seed
        w_k = (np.pi / ribs) * (0.72 + 0.25 * hash1(k + 3, seed))
        h_k = rib_amp * (0.65 + 0.6 * hash1(k + 11, seed))
        tw_k = 0.5 * (hash1(k + 17, seed) - 0.5)
        c = np.clip(1.0 - np.abs(angdiff(tht, a_k + tw_k * T)) / w_k, 0.0, 1.0) ** 0.65
        A = A + h_k * c
    if jag > 0.0:
        jit = 1.0 + jag * (_hash_u32(np.floor(np.arange(nz) * 2.7).astype(np.int64), np.arange(1, dtype=np.int64), seed + 9)
                           - 0.5)
        A = A * jit[:, None]
    ax = rprof * (1.0 + 0.0 * th) * A
    ay = rprof * flatten * A
    P = C + U[None, None, :] * (ax * np.cos(th))[:, :, None] + V[None, None, :] * (ay * np.sin(th))[:, :, None]
    # Material pro Quad
    glow = np.zeros((nz - 1, nth), dtype=bool)
    if vein is not None:
        thc = ((np.arange(nth) + 0.5) * dth)[None, :]
        Tc = 0.5 * (T[:-1] + T[1:])
        a_c = vein.get("a", 0.0) + twist * Tc
        d = np.maximum(0.0, np.abs(angdiff(thc, a_c)) - 0.5 * dth)
        glow = (d < vein.get("ang_w", 0.12)) & (Tc > vein.get("t0", 0.15)) & (Tc < vein.get("t1", 0.85))
    mb = MeshBuilder()
    uv_circ = 2.0 * np.pi * r0 * 0.7
    for i in range(nz):
        for j in range(nth):
            mb.add_vert(P[i, j], (j / nth * (uv_circ / uv_scale), float(T[i, 0]) * L / uv_scale))
    idx = np.arange(nz * nth).reshape(nz, nth)
    for i in range(nz - 1):
        for j in range(nth):
            j2 = (j + 1) % nth
            mb.add_face((int(idx[i, j]), int(idx[i, j2]), int(idx[i + 1, j2]), int(idx[i + 1, j])),
                        "Rock_Glow" if glow[i, j] else mat)
    # Spitze
    tip_p = tip + np.array([0.0, 0.0, 0.0])
    ia = mb.add_vert(tip_p, (0.5 * uv_circ / uv_scale, L / uv_scale))
    for j in range(nth):
        j2 = (j + 1) % nth
        mb.add_face((int(idx[-1, j]), int(idx[-1, j2]), ia), mat)
    # Basis (leicht in den Koerper hinein)
    cb_p = base - Dn * (0.35 * r0 + 0.2)
    ic = mb.add_vert(cb_p, (0.5 * uv_circ / uv_scale, -0.4 / uv_scale))
    for j in range(nth):
        j2 = (j + 1) % nth
        mb.add_face((ic, int(idx[0, j2]), int(idx[0, j])), mat)
    return mb


def _shard_spec(base, tip, r0, seed, **kw):
    d = dict(kind="shard", base=base, tip=tip, r0=r0, seed=seed)
    d.update(kw)
    return d


def _loft_spec(spec, seed):
    d = dict(spec)
    d["kind"] = "loft"
    d["seed"] = seed
    return d


# --- Felsdefinitionen ---------------------------------------------------------
# Alle Hoehen in Metern, z=0 ist die Wasserlinie, z_bot=-16 (Fuss reicht unter
# den Seeboden; der sichtbare Basisradius liegt bei y=-8 m).

def _col(seed, center, z_top, prof, lean=None, nz=40, facet=None, strata=None,
         ridges=None, noise=None, veins=None, apex=None, tune=None, z_bot=-16.0):
    """Facettierte Fels-Saeule (Baustein der Spitzen/Sea Stacks).

    Der Querschnitt ist ein unregelmaessiges Vieleck mit m scharfen Kanten
    (Ecken liegen exakt auf Stuetzvertices, nth = m * k), dazu Schichtbaenke,
    Grate/Rinnen und Rauschen. Die Kanten werden im Mesh als Sharp-Edges
    markiert -> kristallin-scharfe Silhouette.
    """
    prof = sorted(prof, key=lambda p: p[0])
    facet = facet or dict(m=6, q=0, corner_jitter=0.15, k=4)
    m = int(facet.get("m", 6))
    k = int(facet.get("k", 4))
    ph = 2.0 * np.pi * int(facet.get("q", 0)) / m
    facet_eff = dict(m=m, phase=ph, corner_jitter=float(facet.get("corner_jitter", 0.15)))
    sp = dict(
        z_bot=z_bot, z_top=z_top, prof_z=[p[0] for p in prof], prof_r=[p[1] for p in prof],
        center=center, lean=lean or [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)],
        nth=m * k, nz=nz, twist=0.0, facet=facet_eff,
        strata=strata or dict(layer_h=2.7, amp=0.13, tilt1=1.5, tilt2=0.7, tilt3=0.3, ph1=0.4, ph2=1.6, ph3=2.2),
        ridges=ridges or [], noise=noise or dict(amp=0.04, crag=0.024, ang_amp=0.06),
        veins=veins or [],
        tune=tune or dict(ridge_gain=1.12, groove_gain=1.15, jitter_gain=0.5, tilt_gain=1.35,
                          layer_mod_gain=0.55, taper_gain=0.35, strata_gain=1.0),
    )
    if apex:
        sp["apex"] = apex
    return _loft_spec(sp, seed)


def _spire_a_spec():
    # 55 m, Basisradius ~9 m: Buendel aus 5 facettierten Saeulen + Splitter
    return [
        _col(11, (0.0, 0.0), 55.0,
             [(-16.0, 4.0), (-8.0, 5.2), (0.0, 4.9), (8.0, 4.6), (16.0, 4.4), (24.0, 4.0), (32.0, 3.3),
              (40.0, 2.5), (47.0, 1.6), (52.0, 0.8), (55.0, 0.18)],
             lean=[(0.0, 0.0, 0.0), (0.35, 0.3, 0.2), (0.65, 0.9, 0.6), (0.85, 1.8, 0.7), (1.0, 2.5, 0.5)],
             nz=58, facet=dict(m=6, q=1, corner_jitter=0.17, k=4),
             strata=dict(layer_h=2.75, amp=0.15, tilt1=1.6, tilt2=0.8, tilt3=0.35, ph1=0.4, ph2=1.6, ph3=2.2),
             ridges=[_ridge(0.42, 0.24, 0.30, p=0.55, tw=0.5, j=0.05, z0=0.05, z1=1.0, taper=0.1),
                     _ridge(2.60, 0.22, 0.26, p=0.55, tw=0.4, j=0.05, z0=0.0, z1=0.9, taper=0.1),
                     _ridge(4.60, 0.20, 0.28, p=0.55, tw=0.35, j=0.05, z0=0.08, z1=0.95, taper=0.1),
                     _ridge(1.40, 0.32, 0.16, p=1.1, tw=0.5, j=0.04, z0=0.1, z1=0.92, sign=-1.0),
                     _ridge(3.60, 0.30, 0.15, p=1.1, tw=0.45, j=0.04, z0=0.04, z1=0.88, sign=-1.0)],
             veins=[dict(kind="vertical", a=0.9, z0=6.0, z1=41.0, width=0.44, wob=0.14, wob_f=0.17),
                    dict(kind="vertical", a=3.5, z0=18.0, z1=50.0, width=0.36, wob=0.12, wob_f=0.21, wob_ph=1.1),
                    dict(kind="band", z=27.0, a=2.62, arc=0.55, thick=0.46, wob=0.9, ph=0.6)]),
        _col(12, (5.6, 1.4), 44.0,
             [(-16.0, 2.8), (-8.0, 3.8), (0.0, 3.6), (8.0, 3.3), (16.0, 3.1), (24.0, 2.7), (31.0, 2.1),
              (37.0, 1.45), (41.5, 0.75), (44.0, 0.16)],
             lean=[(0.0, 0.0, 0.0), (0.45, 0.4, 0.3), (0.78, 1.4, 0.8), (1.0, 2.6, 1.3)],
             nz=38, facet=dict(m=5, q=1, corner_jitter=0.2, k=4),
             strata=dict(layer_h=2.6, amp=0.15, tilt1=1.4, tilt2=0.7, tilt3=0.3, ph1=1.7, ph2=0.5, ph3=2.8),
             ridges=[_ridge(1.20, 0.26, 0.30, p=0.55, tw=-0.4, j=0.05, z0=0.05, z1=1.0),
                     _ridge(4.20, 0.24, 0.28, p=0.55, tw=-0.35, j=0.05, z0=0.0, z1=0.95),
                     _ridge(2.80, 0.30, 0.16, p=1.1, tw=-0.4, j=0.04, z0=0.06, z1=0.95, sign=-1.0)],
             veins=[dict(kind="vertical", a=5.2, z0=8.0, z1=38.0, width=0.36, wob=0.12, wob_f=0.2)]),
        _col(13, (-5.4, -1.6), 37.0,
             [(-16.0, 2.5), (-8.0, 3.5), (0.0, 3.3), (8.0, 3.0), (17.0, 2.7), (25.0, 2.2), (31.0, 1.5),
              (35.0, 0.8), (37.0, 0.16)],
             lean=[(0.0, 0.0, 0.0), (0.5, -0.4, -0.3), (0.82, -1.3, -0.8), (1.0, -2.0, -1.4)],
             nz=32, facet=dict(m=7, q=2, corner_jitter=0.18, k=3),
             strata=dict(layer_h=2.4, amp=0.15, tilt1=1.5, tilt2=0.6, tilt3=0.3, ph1=2.3, ph2=1.0, ph3=0.5),
             ridges=[_ridge(0.50, 0.26, 0.28, p=0.55, tw=0.45, j=0.05, z0=0.05, z1=1.0),
                     _ridge(3.40, 0.24, 0.30, p=0.55, tw=0.35, j=0.05, z0=0.0, z1=0.95),
                     _ridge(2.00, 0.30, 0.15, p=1.1, tw=0.4, j=0.04, z0=0.08, z1=0.95, sign=-1.0)]),
        _col(14, (1.8, -6.0), 29.0,
             [(-16.0, 2.2), (-8.0, 3.1), (0.0, 2.9), (7.0, 2.7), (14.0, 2.3), (20.0, 1.8), (25.0, 1.2),
              (28.0, 0.6), (29.0, 0.15)],
             lean=[(0.0, 0.0, 0.0), (0.5, 0.4, -0.5), (0.85, 1.2, -1.4), (1.0, 1.8, -2.0)],
             nz=24, facet=dict(m=5, q=2, corner_jitter=0.2, k=3),
             strata=dict(layer_h=2.2, amp=0.16, tilt1=1.3, tilt2=0.6, ph1=0.8, ph2=2.2, ph3=1.1),
             ridges=[_ridge(1.80, 0.25, 0.30, p=0.55, tw=0.4, j=0.05)]),
        _col(15, (-2.6, 5.6), 22.0,
             [(-16.0, 1.9), (-8.0, 2.7), (0.0, 2.5), (6.0, 2.3), (12.0, 1.9), (16.0, 1.5), (19.5, 0.9),
              (21.4, 0.5), (22.0, 0.14)],
             lean=[(0.0, 0.0, 0.0), (0.5, -0.4, 0.4), (0.85, -1.1, 1.1), (1.0, -1.6, 1.5)],
             nz=20, facet=dict(m=6, q=3, corner_jitter=0.19, k=3),
             strata=dict(layer_h=2.15, amp=0.16, tilt1=1.2, tilt2=0.5, ph1=1.4, ph2=0.2, ph3=2.6),
             ridges=[_ridge(4.40, 0.25, 0.30, p=0.55, tw=0.4, j=0.05)]),
        _shard_spec((6.6, -1.8, -7.0), (10.8, -2.6, 33.5), 2.3, 21, nth=12, nz=14, flatten=0.72, ribs=3,
                    rib_amp=0.34, twist=1.3, bend=(0.7, -0.2, 0.0),
                    vein=dict(a=0.6, t0=0.25, t1=0.8, ang_w=0.12)),
    ]


def _spire_b_spec():
    # 38 m, gebogen/ueberhaengend, Basisradius ~7 m: aufstrebender Bogen + Neben- und Stuetzsaeulen
    return [
        _col(31, (0.0, 0.0), 38.0,
             [(-16.0, 3.6), (-8.0, 4.7), (0.0, 4.5), (7.0, 4.3), (13.0, 4.5), (18.0, 4.8), (22.0, 4.3),
              (26.0, 3.6), (30.0, 2.7), (33.5, 1.9), (36.0, 1.15), (37.4, 0.6), (38.0, 0.16)],
             lean=[(0.0, 0.0, 0.0), (0.22, 0.45, 0.1), (0.42, 1.8, 0.4), (0.60, 4.6, 0.8), (0.75, 8.2, 1.2),
                   (0.88, 12.4, 1.2), (1.0, 17.5, 0.8)],
             nz=54, facet=dict(m=6, q=0, corner_jitter=0.17, k=4),
             strata=dict(layer_h=2.5, amp=0.15, tilt1=1.6, tilt2=0.7, tilt3=0.3, ph1=1.2, ph2=0.3, ph3=1.9),
             ridges=[_ridge(0.10, 0.26, 0.32, p=0.55, tw=0.55, j=0.05, z0=0.28, z1=1.03, taper=0.1),
                     _ridge(2.90, 0.24, 0.30, p=0.55, tw=0.40, j=0.05, z0=0.05, z1=0.95, taper=0.1),
                     _ridge(1.55, 0.30, 0.16, p=1.1, tw=0.45, j=0.04, z0=0.08, z1=0.95, sign=-1.0),
                     _ridge(4.40, 0.26, 0.15, p=1.1, tw=0.35, j=0.04, z0=0.12, z1=0.9, sign=-1.0)],
             veins=[dict(kind="vertical", a=0.55, z0=5.0, z1=30.0, width=0.40, wob=0.14, wob_f=0.20),
                    dict(kind="band", z=17.2, a=4.4, arc=0.50, thick=0.44, wob=0.8, ph=2.1)]),
        _col(32, (1.8, 0.9), 32.0,
             [(-16.0, 2.7), (-8.0, 3.6), (0.0, 3.4), (6.0, 3.2), (12.0, 3.1), (17.0, 2.8), (22.0, 2.4),
              (26.0, 1.9), (29.5, 1.25), (31.2, 0.55), (32.0, 0.15)],
             lean=[(0.0, 0.0, 0.0), (0.35, 1.6, 0.25), (0.62, 5.2, 0.8), (0.82, 10.2, 0.9), (1.0, 15.4, 0.7)],
             nz=42, facet=dict(m=5, q=1, corner_jitter=0.2, k=4),
             strata=dict(layer_h=2.35, amp=0.15, tilt1=1.4, tilt2=0.6, tilt3=0.25, ph1=0.6, ph2=2.0, ph3=0.9),
             ridges=[_ridge(2.10, 0.26, 0.30, p=0.55, tw=-0.5, j=0.05, z0=0.06, z1=1.0),
                     _ridge(5.00, 0.24, 0.28, p=0.55, tw=-0.4, j=0.05, z0=0.0, z1=0.95),
                     _ridge(3.50, 0.30, 0.16, p=1.1, tw=-0.45, j=0.04, z0=0.08, z1=0.95, sign=-1.0)],
             veins=[dict(kind="vertical", a=1.4, z0=6.0, z1=27.0, width=0.34, wob=0.12, wob_f=0.22)]),
        _col(33, (-4.2, -1.0), 21.5,
             [(-16.0, 2.3), (-8.0, 3.2), (0.0, 3.0), (5.0, 2.8), (10.0, 2.5), (14.0, 2.1), (17.5, 1.5),
              (20.0, 0.85), (21.5, 0.15)],
             lean=[(0.0, 0.0, 0.0), (0.5, -0.5, -0.3), (0.85, -1.3, -0.9), (1.0, -1.8, -1.4)],
             nz=26, facet=dict(m=5, q=3, corner_jitter=0.2, k=3),
             strata=dict(layer_h=2.2, amp=0.15, tilt1=1.5, tilt2=0.6, ph1=1.8, ph2=0.4, ph3=2.1),
             ridges=[_ridge(1.00, 0.25, 0.30, p=0.55, tw=0.45, j=0.05)]),
        _shard_spec((9.2, 1.0, 12.0), (21.6, 1.5, 36.6), 2.0, 41, nth=12, nz=14, flatten=0.70, ribs=3,
                    rib_amp=0.34, twist=1.5, bend=(0.9, 0.2, 0.0),
                    vein=dict(a=0.5, t0=0.3, t1=0.82, ang_w=0.12)),
    ]


def _spire_c_spec():
    # Cluster aus 4 facettierten Nadeln, max. 48 m, Basisradius ~15 m
    return [
        _col(51, (0.0, 0.0), 48.0,
             [(-16.0, 4.4), (-8.0, 5.8), (0.0, 5.5), (9.0, 5.1), (18.0, 4.7), (26.0, 4.2), (33.0, 3.4),
              (39.5, 2.4), (44.0, 1.5), (46.8, 0.8), (48.0, 0.16)],
             lean=[(0.0, 0.0, 0.0), (0.3, 0.5, 0.3), (0.58, -0.4, 0.8), (0.82, 1.0, 1.0), (1.0, 2.6, 0.6)],
             nz=56, facet=dict(m=6, q=1, corner_jitter=0.18, k=4),
             strata=dict(layer_h=2.7, amp=0.15, tilt1=1.6, tilt2=0.75, tilt3=0.3, ph1=0.2, ph2=1.1, ph3=0.5),
             ridges=[_ridge(0.25, 0.24, 0.32, p=0.55, tw=0.5, j=0.05, z0=0.05, z1=1.0, taper=0.1),
                     _ridge(2.45, 0.22, 0.28, p=0.55, tw=0.4, j=0.05, z0=0.0, z1=0.92, taper=0.1),
                     _ridge(4.55, 0.22, 0.30, p=0.55, tw=0.35, j=0.05, z0=0.06, z1=0.95, taper=0.1),
                     _ridge(1.35, 0.32, 0.16, p=1.1, tw=0.5, j=0.04, z0=0.1, z1=0.94, sign=-1.0),
                     _ridge(3.55, 0.30, 0.15, p=1.1, tw=0.45, j=0.04, z0=0.05, z1=0.9, sign=-1.0)],
             veins=[dict(kind="vertical", a=0.9, z0=5.0, z1=37.0, width=0.42, wob=0.14, wob_f=0.18),
                    dict(kind="band", z=23.0, a=3.5, arc=0.55, thick=0.46, wob=0.9, ph=0.4)]),
        _col(52, (-7.8, 2.9), 38.5,
             [(-16.0, 2.9), (-8.0, 4.0), (0.0, 3.8), (8.0, 3.5), (16.0, 3.2), (23.0, 2.7), (29.0, 2.1),
              (33.5, 1.4), (36.8, 0.75), (38.5, 0.16)],
             lean=[(0.0, 0.0, 0.0), (0.35, -0.6, -0.3), (0.65, -1.5, -0.6), (0.85, -2.4, -0.8), (1.0, -3.0, -0.6)],
             nz=42, facet=dict(m=5, q=1, corner_jitter=0.2, k=4),
             strata=dict(layer_h=2.45, amp=0.15, tilt1=1.5, tilt2=0.65, tilt3=0.3, ph1=2.0, ph2=0.6, ph3=1.2),
             ridges=[_ridge(0.55, 0.25, 0.30, p=0.55, tw=0.5, j=0.05, z0=0.05, z1=1.0),
                     _ridge(2.80, 0.23, 0.28, p=0.55, tw=0.4, j=0.05, z0=0.0, z1=0.95),
                     _ridge(4.60, 0.22, 0.30, p=0.55, tw=0.35, j=0.05, z0=0.06, z1=0.92),
                     _ridge(1.65, 0.30, 0.16, p=1.1, tw=0.45, j=0.04, z0=0.08, z1=0.95, sign=-1.0)],
             veins=[dict(kind="vertical", a=2.9, z0=6.0, z1=30.0, width=0.36, wob=0.13, wob_f=0.2)]),
        _col(53, (6.6, -4.6), 33.0,
             [(-16.0, 2.6), (-8.0, 3.5), (0.0, 3.3), (8.0, 3.0), (15.0, 2.6), (21.0, 2.1), (26.0, 1.55),
              (29.5, 0.95), (32.0, 0.42), (33.0, 0.15)],
             lean=[(0.0, 0.0, 0.0), (0.4, 0.6, 0.3), (0.7, 1.7, 0.6), (0.9, 2.8, 0.7), (1.0, 3.4, 0.5)],
             nz=34, facet=dict(m=7, q=2, corner_jitter=0.18, k=3),
             strata=dict(layer_h=2.3, amp=0.15, tilt1=1.4, tilt2=0.6, tilt3=0.25, ph1=0.9, ph2=2.4, ph3=0.3),
             ridges=[_ridge(0.90, 0.26, 0.30, p=0.55, tw=0.45, j=0.05, z0=0.05, z1=1.0),
                     _ridge(3.50, 0.24, 0.28, p=0.55, tw=0.35, j=0.05, z0=0.0, z1=0.95),
                     _ridge(1.90, 0.30, 0.16, p=1.1, tw=0.4, j=0.04, z0=0.08, z1=0.94, sign=-1.0)],
             veins=[dict(kind="band", z=14.0, a=1.2, arc=0.58, thick=0.42, wob=0.7, ph=1.2)]),
        _col(54, (8.0, 5.8), 25.0,
             [(-16.0, 2.1), (-8.0, 2.8), (0.0, 2.6), (6.0, 2.4), (12.0, 2.0), (17.0, 1.55), (21.0, 1.0),
              (23.8, 0.5), (25.0, 0.14)],
             lean=[(0.0, 0.0, 0.0), (0.4, 0.5, 0.3), (0.7, 1.3, 0.6), (1.0, 2.4, 0.8)],
             nz=24, facet=dict(m=5, q=2, corner_jitter=0.2, k=3),
             strata=dict(layer_h=2.15, amp=0.15, tilt1=1.3, tilt2=0.55, ph1=1.7, ph2=0.5, ph3=2.0),
             ridges=[_ridge(0.30, 0.25, 0.30, p=0.55, tw=0.4, j=0.05),
                     _ridge(3.00, 0.24, 0.28, p=0.55, tw=0.35, j=0.05, z0=0.0, z1=0.95)]),
    ]


def _spire_d_spec():
    # Hero-Nadel: 75 m, Basisradius ~12 m; 5 Saeulen + 3 Splitter
    return [
        _col(61, (0.0, 0.0), 75.0,
             [(-16.0, 4.8), (-8.0, 6.6), (0.0, 6.3), (10.0, 5.8), (18.0, 5.7), (26.0, 5.5), (34.0, 4.9),
              (42.0, 4.3), (50.0, 3.5), (58.0, 2.6), (65.0, 1.7), (70.5, 1.05), (73.2, 0.58), (75.0, 0.16)],
             lean=[(0.0, 0.0, 0.0), (0.28, 1.2, 0.6), (0.52, -0.7, 1.6), (0.74, 0.6, 1.8), (0.90, 2.4, 1.1), (1.0, 4.2, 0.4)],
             nz=47, facet=dict(m=6, q=1, corner_jitter=0.18, k=4),
             strata=dict(layer_h=3.05, amp=0.15, tilt1=1.9, tilt2=0.9, tilt3=0.35, ph1=0.7, ph2=2.0, ph3=0.3),
             ridges=[_ridge(0.15, 0.26, 0.32, p=0.52, tw=1.05, j=0.05, z0=0.05, z1=1.0, taper=0.1),
                     _ridge(2.55, 0.25, 0.30, p=0.52, tw=1.10, j=0.05, z0=0.0, z1=0.95, taper=0.1),
                     _ridge(4.75, 0.24, 0.30, p=0.52, tw=0.95, j=0.05, z0=0.06, z1=0.95, taper=0.1),
                     _ridge(1.40, 0.32, 0.16, p=1.1, tw=0.9, j=0.04, z0=0.08, z1=0.94, sign=-1.0),
                     _ridge(3.65, 0.30, 0.15, p=1.1, tw=0.8, j=0.04, z0=0.04, z1=0.9, sign=-1.0),
                     _ridge(5.65, 0.28, 0.15, p=1.1, tw=0.75, j=0.04, z0=0.1, z1=0.92, sign=-1.0)],
             veins=[dict(kind="vertical", a=0.42, z0=4.0, z1=59.0, width=0.48, wob=0.16, wob_f=0.15, wob_ph=0.3),
                    dict(kind="vertical", a=3.05, z0=14.0, z1=67.0, width=0.42, wob=0.14, wob_f=0.18, wob_ph=1.6),
                    dict(kind="band", z=34.8, a=1.35, arc=0.55, thick=0.5, wob=0.9, ph=1.0),
                    dict(kind="band", z=56.0, a=5.2, arc=0.48, thick=0.46, wob=0.8, ph=2.6)]),
        _col(62, (-7.2, 2.9), 63.0,
             [(-16.0, 3.5), (-8.0, 4.7), (0.0, 4.5), (9.0, 4.2), (18.0, 4.0), (28.0, 3.6), (38.0, 3.0),
              (47.0, 2.3), (54.0, 1.55), (59.0, 0.9), (61.8, 0.48), (63.0, 0.15)],
             lean=[(0.0, 0.0, 0.0), (0.4, -0.6, 0.3), (0.75, -1.8, 0.8), (1.0, -2.8, 1.2)],
             nz=36, facet=dict(m=5, q=1, corner_jitter=0.2, k=4),
             strata=dict(layer_h=2.85, amp=0.15, tilt1=1.6, tilt2=0.8, tilt3=0.3, ph1=1.9, ph2=0.4, ph3=2.5),
             ridges=[_ridge(1.35, 0.26, 0.30, p=0.52, tw=-0.6, j=0.05, z0=0.05, z1=1.0, taper=0.1),
                     _ridge(3.80, 0.24, 0.28, p=0.52, tw=-0.5, j=0.05, z0=0.0, z1=0.95, taper=0.1),
                     _ridge(5.40, 0.22, 0.30, p=0.52, tw=-0.45, j=0.05, z0=0.06, z1=0.92, taper=0.1),
                     _ridge(2.60, 0.30, 0.16, p=1.1, tw=-0.55, j=0.04, z0=0.08, z1=0.94, sign=-1.0)],
             veins=[dict(kind="vertical", a=0.8, z0=8.0, z1=50.0, width=0.40, wob=0.14, wob_f=0.17),
                    dict(kind="band", z=30.0, a=3.9, arc=0.5, thick=0.44, wob=0.8, ph=0.7)]),
        _col(63, (6.8, -3.1), 56.0,
             [(-16.0, 3.2), (-8.0, 4.4), (0.0, 4.2), (9.0, 3.9), (18.0, 3.6), (27.0, 3.2), (36.0, 2.6),
              (44.0, 1.95), (50.0, 1.3), (54.0, 0.72), (56.0, 0.15)],
             lean=[(0.0, 0.0, 0.0), (0.5, 0.7, -0.4), (1.0, 2.2, -0.8)],
             nz=30, facet=dict(m=7, q=2, corner_jitter=0.18, k=3),
             strata=dict(layer_h=2.75, amp=0.15, tilt1=1.5, tilt2=0.7, tilt3=0.3, ph1=0.3, ph2=1.6, ph3=2.9),
             ridges=[_ridge(2.20, 0.26, 0.30, p=0.52, tw=0.65, j=0.05, z0=0.05, z1=1.0, taper=0.1),
                     _ridge(4.70, 0.24, 0.28, p=0.52, tw=0.55, j=0.05, z0=0.0, z1=0.95, taper=0.1),
                     _ridge(0.60, 0.22, 0.30, p=0.52, tw=0.5, j=0.05, z0=0.06, z1=0.92, taper=0.1),
                     _ridge(3.45, 0.30, 0.16, p=1.1, tw=0.6, j=0.04, z0=0.08, z1=0.94, sign=-1.0)],
             veins=[dict(kind="vertical", a=4.0, z0=10.0, z1=46.0, width=0.38, wob=0.13, wob_f=0.19)]),
        _col(64, (-1.4, -7.2), 43.0,
             [(-16.0, 2.7), (-8.0, 3.7), (0.0, 3.5), (8.0, 3.2), (16.0, 2.9), (24.0, 2.4), (32.0, 1.8),
              (38.0, 1.15), (41.5, 0.6), (43.0, 0.15)],
             lean=[(0.0, 0.0, 0.0), (0.5, -0.4, -0.6), (0.85, -1.0, -1.7), (1.0, -1.4, -2.2)],
             nz=24, facet=dict(m=5, q=3, corner_jitter=0.2, k=3),
             strata=dict(layer_h=2.45, amp=0.15, tilt1=1.4, tilt2=0.65, tilt3=0.25, ph1=1.4, ph2=2.3, ph3=0.8),
             ridges=[_ridge(0.80, 0.26, 0.30, p=0.52, tw=-0.5, j=0.05, z0=0.05, z1=1.0),
                     _ridge(3.30, 0.24, 0.28, p=0.52, tw=-0.4, j=0.05, z0=0.0, z1=0.95),
                     _ridge(5.20, 0.22, 0.30, p=0.52, tw=-0.35, j=0.05, z0=0.06, z1=0.92),
                     _ridge(2.05, 0.30, 0.16, p=1.1, tw=-0.45, j=0.04, z0=0.08, z1=0.94, sign=-1.0)]),
        _col(65, (3.2, 7.8), 35.0,
             [(-16.0, 2.4), (-8.0, 3.3), (0.0, 3.1), (7.0, 2.9), (14.0, 2.6), (20.0, 2.2), (26.0, 1.7),
              (30.5, 1.1), (33.5, 0.5), (35.0, 0.15)],
             lean=[(0.0, 0.0, 0.0), (0.45, 0.5, 0.6), (0.8, 1.4, 1.7), (1.0, 2.2, 2.4)],
             nz=22, facet=dict(m=6, q=2, corner_jitter=0.19, k=3),
             strata=dict(layer_h=2.3, amp=0.16, tilt1=1.3, tilt2=0.6, tilt3=0.25, ph1=0.5, ph2=1.9, ph3=2.6),
             ridges=[_ridge(1.90, 0.26, 0.30, p=0.52, tw=0.55, j=0.05, z0=0.05, z1=1.0),
                     _ridge(4.60, 0.24, 0.28, p=0.52, tw=0.45, j=0.05, z0=0.0, z1=0.95),
                     _ridge(3.20, 0.30, 0.16, p=1.1, tw=0.5, j=0.04, z0=0.08, z1=0.94, sign=-1.0)]),
        _shard_spec((-9.2, -2.2, 6.0), (-14.6, -3.8, 38.0), 2.3, 71, nth=12, nz=13, flatten=0.70, ribs=3,
                    rib_amp=0.34, twist=1.6, bend=(-0.9, -0.4, 0.0),
                    vein=dict(a=0.7, t0=0.3, t1=0.84, ang_w=0.11)),
        _shard_spec((10.2, 3.0, 5.0), (15.4, 5.2, 31.0), 2.1, 72, nth=12, nz=12, flatten=0.66, ribs=3,
                    rib_amp=0.34, twist=1.3, bend=(0.8, 0.5, 0.0)),
        _shard_spec((3.0, 0.8, 63.0), (6.4, 1.2, 74.6), 1.7, 73, nth=10, nz=8, flatten=0.70, ribs=3,
                    rib_amp=0.32, twist=1.4, bend=(0.5, 0.1, 0.0)),
    ]


def _seastack_a_spec():
    # Breiter Pilzfelsen mit Ueberhang, 28 m hoch, Basisradius ~10 m
    main = _col(81, (0.0, 0.0), 27.3,
                [(-16.0, 6.6), (-8.0, 8.8), (0.0, 8.4), (4.0, 7.6), (8.0, 6.5), (11.5, 6.0), (14.5, 7.3),
                 (17.5, 9.4), (20.5, 10.9), (23.0, 11.2), (25.0, 10.2), (26.3, 8.4), (27.0, 5.8), (27.3, 3.6)],
                lean=[(0.0, 0.0, 0.0), (0.30, 0.2, 0.0), (0.52, 0.5, 0.1), (0.66, 1.5, 0.3), (0.82, 2.9, 0.5),
                      (0.94, 3.5, 0.5), (1.0, 3.7, 0.4)],
                nz=58, facet=dict(m=8, q=1, corner_jitter=0.2, k=5),
                strata=dict(layer_h=2.1, amp=0.15, tilt1=1.7, tilt2=0.8, tilt3=0.35, ph1=0.9, ph2=2.2, ph3=0.5),
                ridges=[_ridge(0.30, 0.24, 0.34, p=0.55, tw=0.35, j=0.05, z0=0.1, z1=1.0, taper=0.1),
                        _ridge(2.40, 0.22, 0.30, p=0.55, tw=-0.3, j=0.05, z0=0.0, z1=0.95, taper=0.1),
                        _ridge(4.60, 0.24, 0.32, p=0.55, tw=0.3, j=0.05, z0=0.05, z1=0.95, taper=0.1),
                        _ridge(1.35, 0.34, 0.17, p=1.1, tw=0.4, j=0.04, z0=0.15, z1=0.9, sign=-1.0),
                        _ridge(3.50, 0.32, 0.16, p=1.1, tw=0.35, j=0.04, z0=0.1, z1=0.88, sign=-1.0),
                        _ridge(5.60, 0.30, 0.16, p=1.1, tw=0.3, j=0.04, z0=0.12, z1=0.9, sign=-1.0)],
                noise=dict(amp=0.045, crag=0.026, ang_amp=0.07),
                veins=[dict(kind="vertical", a=2.95, z0=4.0, z1=21.0, width=0.44, wob=0.13, wob_f=0.2),
                       dict(kind="band", z=18.4, a=0.9, arc=0.62, thick=0.46, wob=0.8, ph=0.5)],
                apex=dict(dx=0.4, dy=0.2, dz=0.5))
    crown = [
        _shard_spec((6.6, 1.4, 24.2), (8.8, 2.4, 27.9), 2.6, 91, nth=10, nz=9, flatten=0.72, ribs=3, rib_amp=0.36,
                    twist=1.2, bend=(0.5, 0.2, 0.0)),
        _shard_spec((-4.2, 2.6, 24.6), (-6.5, 3.6, 28.1), 2.4, 92, nth=10, nz=9, flatten=0.74, ribs=3, rib_amp=0.34,
                    twist=1.0, bend=(-0.5, 0.2, 0.0)),
        _shard_spec((1.8, -6.4, 23.6), (2.6, -8.9, 27.4), 2.5, 93, nth=10, nz=9, flatten=0.70, ribs=3, rib_amp=0.34,
                    twist=1.3, bend=(0.3, -0.5, 0.0)),
        _shard_spec((5.4, -4.4, 23.8), (7.1, -6.5, 27.6), 2.1, 94, nth=10, nz=8, flatten=0.72, ribs=2, rib_amp=0.34,
                    twist=1.1, bend=(0.4, -0.3, 0.0)),
        _shard_spec((-1.8, 6.2, 23.6), (-2.9, 8.5, 27.2), 2.2, 96, nth=10, nz=8, flatten=0.72, ribs=3, rib_amp=0.34,
                    twist=1.1, bend=(-0.3, 0.5, 0.0)),
        _shard_spec((3.4, 1.8, 25.6), (4.7, 2.6, 28.7), 1.8, 97, nth=10, nz=8, flatten=0.72, ribs=3, rib_amp=0.34,
                    twist=1.2, bend=(0.3, 0.2, 0.0)),
    ]
    return [main] + crown


def _seastack_b_spec():
    # Gedrungener Block, 18 m hoch, Basisradius ~12 m, gebrochene Krone aus 6 Saeulen
    return [
        _col(101, (0.0, 0.0), 17.8,
             [(-16.0, 3.3), (-8.0, 4.5), (0.0, 4.3), (4.0, 4.1), (8.0, 3.8), (11.0, 3.2), (13.5, 2.5),
              (15.5, 1.7), (17.0, 0.9), (17.8, 0.18)],
             lean=[(0.0, 0.0, 0.0), (0.4, 0.3, 0.2), (0.7, -0.3, 0.4), (1.0, 0.8, 0.6)],
             nz=38, facet=dict(m=6, q=1, corner_jitter=0.2, k=4),
             strata=dict(layer_h=2.55, amp=0.16, tilt1=1.8, tilt2=0.8, tilt3=0.35, ph1=0.3, ph2=1.5, ph3=2.4),
             ridges=[_ridge(0.20, 0.25, 0.32, p=0.55, tw=0.35, j=0.05, z0=0.05, z1=1.0, taper=0.1),
                     _ridge(2.95, 0.24, 0.30, p=0.55, tw=0.35, j=0.05, z0=0.0, z1=0.95, taper=0.1),
                     _ridge(4.90, 0.24, 0.32, p=0.55, tw=-0.3, j=0.05, z0=0.05, z1=0.95, taper=0.1),
                     _ridge(1.60, 0.32, 0.17, p=1.1, tw=0.4, j=0.04, z0=0.08, z1=0.94, sign=-1.0),
                     _ridge(3.95, 0.30, 0.16, p=1.1, tw=0.35, j=0.04, z0=0.06, z1=0.9, sign=-1.0)],
             veins=[dict(kind="vertical", a=4.05, z0=2.0, z1=13.5, width=0.44, wob=0.14, wob_f=0.25),
                    dict(kind="band", z=8.4, a=1.3, arc=0.58, thick=0.44, wob=0.7, ph=1.8)],
             apex=dict(dx=0.3, dy=0.2, dz=0.4)),
        _col(102, (-6.0, 2.0), 15.8,
             [(-16.0, 2.9), (-8.0, 4.0), (0.0, 3.8), (4.0, 3.6), (8.0, 3.3), (11.0, 2.8), (13.5, 2.1),
              (15.0, 1.25), (15.8, 0.18)],
             lean=[(0.0, 0.0, 0.0), (0.5, -0.6, 0.3), (1.0, -1.6, 0.7)],
             nz=32, facet=dict(m=5, q=1, corner_jitter=0.21, k=4),
             strata=dict(layer_h=2.3, amp=0.16, tilt1=1.5, tilt2=0.7, tilt3=0.3, ph1=1.4, ph2=0.4, ph3=2.0),
             ridges=[_ridge(1.20, 0.25, 0.30, p=0.55, tw=-0.4, j=0.05, z0=0.05, z1=1.0),
                     _ridge(3.80, 0.24, 0.28, p=0.55, tw=-0.35, j=0.05, z0=0.0, z1=0.95),
                     _ridge(2.50, 0.30, 0.16, p=1.1, tw=-0.4, j=0.04, z0=0.08, z1=0.94, sign=-1.0)]),
        _col(103, (5.8, -2.1), 16.5,
             [(-16.0, 2.8), (-8.0, 3.9), (0.0, 3.7), (4.0, 3.5), (8.0, 3.2), (11.0, 2.7), (13.5, 2.0),
              (15.2, 1.2), (16.5, 0.18)],
             lean=[(0.0, 0.0, 0.0), (0.5, 0.6, -0.3), (1.0, 1.5, -0.6)],
             nz=32, facet=dict(m=7, q=2, corner_jitter=0.19, k=3),
             strata=dict(layer_h=2.4, amp=0.16, tilt1=1.6, tilt2=0.7, tilt3=0.3, ph1=2.3, ph2=0.8, ph3=1.5),
             ridges=[_ridge(2.60, 0.25, 0.30, p=0.55, tw=0.45, j=0.05, z0=0.05, z1=1.0),
                     _ridge(5.20, 0.24, 0.28, p=0.55, tw=0.35, j=0.05, z0=0.0, z1=0.95),
                     _ridge(4.00, 0.30, 0.16, p=1.1, tw=0.4, j=0.04, z0=0.08, z1=0.94, sign=-1.0)]),
        _col(104, (1.6, 6.0), 13.5,
             [(-16.0, 2.5), (-8.0, 3.5), (0.0, 3.3), (3.0, 3.15), (6.0, 2.9), (9.0, 2.4), (11.0, 1.8),
              (12.6, 1.1), (13.5, 0.18)],
             lean=[(0.0, 0.0, 0.0), (0.5, 0.4, 0.5), (1.0, 1.0, 1.2)],
             nz=26, facet=dict(m=5, q=2, corner_jitter=0.21, k=3),
             strata=dict(layer_h=2.15, amp=0.16, tilt1=1.4, tilt2=0.6, ph1=0.6, ph2=2.1, ph3=0.9),
             ridges=[_ridge(1.90, 0.25, 0.30, p=0.55, tw=-0.4, j=0.05, z0=0.05, z1=1.0)]),
        _col(105, (-1.8, -6.1), 13.0,
             [(-16.0, 2.4), (-8.0, 3.4), (0.0, 3.2), (3.0, 3.05), (6.0, 2.8), (9.0, 2.3), (10.8, 1.7),
              (12.2, 1.05), (13.0, 0.18)],
             lean=[(0.0, 0.0, 0.0), (0.5, -0.4, -0.5), (1.0, -1.0, -1.2)],
             nz=26, facet=dict(m=6, q=3, corner_jitter=0.2, k=3),
             strata=dict(layer_h=2.1, amp=0.16, tilt1=1.3, tilt2=0.6, ph1=1.9, ph2=0.3, ph3=2.4),
             ridges=[_ridge(4.30, 0.25, 0.30, p=0.55, tw=0.4, j=0.05, z0=0.05, z1=1.0)]),
        _col(106, (1.0, 1.2), 18.2,
             [(-16.0, 2.3), (-8.0, 3.3), (0.0, 3.1), (4.0, 2.95), (8.0, 2.7), (11.0, 2.2), (14.0, 1.6),
              (16.0, 1.0), (17.3, 0.5), (18.2, 0.16)],
             lean=[(0.0, 0.0, 0.0), (0.5, 0.5, 0.4), (1.0, 1.6, 1.0)],
             nz=28, facet=dict(m=5, q=4, corner_jitter=0.21, k=3),
             strata=dict(layer_h=2.2, amp=0.155, tilt1=1.4, tilt2=0.6, ph1=0.2, ph2=1.7, ph3=2.9),
             ridges=[_ridge(0.70, 0.25, 0.30, p=0.55, tw=-0.45, j=0.05, z0=0.05, z1=1.0)]),
        _shard_spec((7.8, 2.2, -8.0), (11.6, 3.6, 7.0), 2.4, 115, nth=12, nz=11, flatten=0.72, ribs=3,
                    rib_amp=0.34, twist=0.9, bend=(0.7, 0.3, 0.0)),
        _shard_spec((-7.8, -1.8, -8.0), (-11.6, -2.8, 6.2), 2.3, 117, nth=12, nz=10, flatten=0.72, ribs=3,
                    rib_amp=0.34, twist=-0.8, bend=(-0.7, -0.3, 0.0)),
    ]


def _build_pieces(pieces):
    """Baut alle Teile eines Fels-Assets und wendet die globalen Kunst-Knobs an.

    tune: ridge_gain (hoehere Grate), groove_gain (tiefere Rinnen),
    jitter_gain (staerkerer Schichtversatz der Grate), tilt_gain (schraegere
    Schichtbaenke), layer_mod_gain (staerkerer Wechsel der Grate pro Schicht).
    """
    mb = MeshBuilder()
    for p in pieces:
        p = dict(p)
        kind = p.pop("kind")
        seed = p.pop("seed")
        if kind == "loft":
            tune = p.pop("tune", {})
            rg = tune.get("ridge_gain", 1.32)
            gg = tune.get("groove_gain", 1.36)
            jg = tune.get("jitter_gain", 0.72)
            tg = tune.get("tilt_gain", 1.6)
            lmg = tune.get("layer_mod_gain", 0.55)
            tapg = tune.get("taper_gain", 0.5)
            ridges = []
            for rd0 in p.get("ridges", []):
                rd = dict(rd0)
                rd["j"] = rd["j"] * jg
                rd["taper"] = rd.get("taper", 0.0) * tapg
                if rd["sign"] > 0:
                    rd["h"] = rd["h"] * rg
                    rd["p"] = max(0.44, rd["p"] - 0.14)
                    rd["w"] = rd["w"] * 0.88
                    rd["layer_mod"] = min(0.62, rd["layer_mod"] * lmg)
                else:
                    rd["h"] = rd["h"] * gg
                    rd["p"] = min(1.6, rd["p"] + 0.08)
                    rd["layer_mod"] = min(0.55, rd["layer_mod"] * lmg)
                ridges.append(rd)
            p["ridges"] = ridges
            st = p.get("strata")
            if st:
                st = dict(st)
                st["amp"] = st.get("amp", 0.11) * tune.get("strata_gain", 0.74)
                st["tilt1"] = st.get("tilt1", 1.2) * tg
                st["tilt2"] = st.get("tilt2", 0.5) * tg
                st["tilt3"] = st.get("tilt3", 0.0) * tg + 0.28
                st.setdefault("wob", 0.62)
                st.setdefault("wob_f", 0.23)
                p["strata"] = st
            mb.merge(build_rock_piece(p, seed))
        elif kind == "shard":
            mb.merge(build_shard(seed=seed, **p))
        else:
            raise ValueError("unknown piece kind: %r" % kind)
    return mb


ROCK_BUILDERS = {
    "spire_a": _spire_a_spec,
    "spire_b": _spire_b_spec,
    "spire_c": _spire_c_spec,
    "spire_d": _spire_d_spec,
    "seastack_a": _seastack_a_spec,
    "seastack_b": _seastack_b_spec,
}
ROCK_NAMES = ["spire_a", "spire_b", "spire_c", "spire_d", "seastack_a", "seastack_b"]


def build_rock_mesh(name):
    return _build_pieces(ROCK_BUILDERS[name]())


# ============================================================================
# 4. Materialien (Export + Vorschau)
# ============================================================================

def get_export_material(name):
    """Einfaches PBR-Material mit kanonischem Namen fuer den GLB-Export."""
    import bpy
    mat = bpy.data.materials.get(name)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    if bsdf is None:
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        nt.links.new(bsdf.outputs[0], out.inputs[0])
    spec = {
        "Rock_Strata": dict(base=HEX["rose"], rough=0.78, metallic=0.0),
        "Rock_Glow": dict(base=HEX["cyan"], rough=0.35, metallic=0.0, emit=HEX["cyan"], emit_strength=4.0),
        "Seabed_Sand": dict(base=HEX["sand"], rough=0.88, metallic=0.0),
        "Coral_Body": dict(base=HEX["coral"], rough=0.55, metallic=0.0),
        "Coral_Emit": dict(base=HEX["violet"], rough=0.4, metallic=0.0, emit="#B05CD8", emit_strength=4.0),
        "Kelp": dict(base=HEX["kelp"], rough=0.5, metallic=0.0),
    }.get(name, dict(base="#888888", rough=0.7, metallic=0.0))
    bsdf.inputs["Base Color"].default_value = hex_rgba(spec["base"])
    bsdf.inputs["Roughness"].default_value = spec["rough"]
    bsdf.inputs["Metallic"].default_value = spec["metallic"]
    if "emit" in spec:
        bsdf.inputs["Emission Color"].default_value = hex_rgba(spec["emit"])
        bsdf.inputs["Emission Strength"].default_value = spec["emit_strength"]
    mat.use_backface_culling = True
    return mat


# --- Vorschau-Materialien (nur fuer Cycles-Renderings, nicht im GLB) ---------

def _nt_helpers(nt):
    def new(typ, x=0, y=0, **props):
        n = nt.nodes.new(typ)
        n.location = (x, y)
        for k, v in props.items():
            setattr(n, k, v)
        return n

    def ramp(n, stops):
        els = n.color_ramp.elements
        while len(els) > 1:
            els.remove(els[-1])
        els[0].position = stops[0][0]
        els[0].color = hex_rgba(stops[0][1])
        for pos, hx in stops[1:]:
            e = els.new(pos)
            e.color = hex_rgba(hx)
        return n

    return new, ramp


def build_preview_materials(flavor="default", glow_strength=7.0):
    """Erzeugt prozedurale Vorschau-Materialien (nur fuer Cycles, nicht im GLB)."""
    import bpy
    mats = {}
    rock_scale = 0.17 if flavor == "island" else (0.30 if flavor != "flora" else 1.9)
    coral_scale = 1.6
    is_flora = flavor == "flora"

    def is_sock(v):
        return hasattr(v, "node") and hasattr(v, "is_linked")

    class MB:
        def __init__(self, name):
            old = bpy.data.materials.get(name)
            if old is not None:
                bpy.data.materials.remove(old)
            self.mat = bpy.data.materials.new(name)
            self.mat.use_nodes = True
            self.nt = self.mat.node_tree
            self.nt.nodes.clear()
            self.out = self.nt.nodes.new("ShaderNodeOutputMaterial")
            self.out.location = (900, 0)

        def n(self, typ, x=0, y=0, **props):
            nd = self.nt.nodes.new(typ)
            nd.location = (x, y)
            for k, v in props.items():
                setattr(nd, k, v)
            return nd

        def l(self, a, b):
            self.nt.links.new(a, b)

        def ramp(self, stops, x=0, y=0, interp="LINEAR"):
            nd = self.n("ShaderNodeValToRGB", x, y)
            cr = nd.color_ramp
            cr.interpolation = interp
            els = cr.elements
            while len(els) > 1:
                els.remove(els[-1])
            els[0].position = stops[0][0]
            els[0].color = hex_rgba(stops[0][1])
            for pos, hx in stops[1:]:
                e = els.new(pos)
                e.color = hex_rgba(hx)
            return nd

        def objco(self, scale=1.0, x=-1100, y=0):
            tc = self.n("ShaderNodeTexCoord", x, y)
            mp = self.n("ShaderNodeMapping", x + 170, y)
            mp.inputs["Scale"].default_value = (scale, scale, scale)
            self.l(tc.outputs["Object"], mp.inputs["Vector"])
            return mp.outputs["Vector"]

        def noise(self, vec, scale=2.0, detail=6.0, rough=0.6, distortion=0.0, x=0, y=0):
            nd = self.n("ShaderNodeTexNoise", x, y)
            nd.inputs["Scale"].default_value = scale
            nd.inputs["Detail"].default_value = detail
            nd.inputs["Roughness"].default_value = rough
            nd.inputs["Distortion"].default_value = distortion
            if vec is not None:
                self.l(vec, nd.inputs["Vector"])
            return nd

        def wave(self, vec, scale=1.7, distortion=4.0, detail=2.0, detail_scale=1.2, x=0, y=0,
                 bands_direction="Z", wave_profile="SIN"):
            nd = self.n("ShaderNodeTexWave", x, y)
            nd.wave_type = "BANDS"
            nd.bands_direction = bands_direction
            nd.wave_profile = wave_profile
            nd.inputs["Scale"].default_value = scale
            nd.inputs["Distortion"].default_value = distortion
            nd.inputs["Detail"].default_value = detail
            nd.inputs["Detail Scale"].default_value = detail_scale
            if vec is not None:
                self.l(vec, nd.inputs["Vector"])
            return nd

        def mix(self, fac, c1, c2, x=0, y=0, blend="MIX"):
            nd = self.n("ShaderNodeMixRGB", x, y)
            nd.blend_type = blend
            if is_sock(fac):
                self.l(fac, nd.inputs["Factor"])
            else:
                nd.inputs["Factor"].default_value = float(fac)
            for sockname, val in (("Color1", c1), ("Color2", c2)):
                sock = nd.inputs[sockname]
                if is_sock(val):
                    self.l(val, sock)
                elif isinstance(val, (tuple, list)):
                    sock.default_value = val if len(val) == 4 else hex_rgba(val)
                else:
                    sock.default_value = hex_rgba(val)
            return nd

        def math(self, op, a, b=None, x=0, y=0, clamp=False):
            nd = self.n("ShaderNodeMath", x, y)
            nd.operation = op
            nd.use_clamp = clamp
            for i, v in enumerate((a, b)):
                if v is None:
                    continue
                if is_sock(v):
                    self.l(v, nd.inputs[i])
                else:
                    nd.inputs[i].default_value = float(v)
            return nd

        def principled(self, x=650, y=0, **inputs):
            nd = self.n("ShaderNodeBsdfPrincipled", x, y)
            for k, v in inputs.items():
                sock = nd.inputs.get(k)
                if sock is None:
                    continue
                if is_sock(v):
                    self.l(v, sock)
                elif isinstance(v, (tuple, list)):
                    sock.default_value = v if len(v) == 4 else hex_rgba(v)
                else:
                    sock.default_value = v
            self.l(nd.outputs["BSDF"], self.out.inputs["Surface"])
            return nd

        def bump(self, height, strength=0.4, distance=0.3, normal=None, x=0, y=0):
            nd = self.n("ShaderNodeBump", x, y)
            nd.inputs["Strength"].default_value = strength
            nd.inputs["Distance"].default_value = distance
            if is_sock(height):
                self.l(height, nd.inputs["Height"])
            if normal is not None:
                self.l(normal, nd.inputs["Normal"])
            return nd

    # ---------------- Rock_Strata ----------------
    b = MB("Rock_Strata")
    obj = b.objco(rock_scale)
    nb = b.noise(obj, scale=2.6, detail=9.0, rough=0.62, distortion=0.45, x=-700, y=260)
    ramp = b.ramp([(0.24, "#6E372E"), (0.36, "#A15446"), (0.47, "#C87A65"), (0.58, "#DFA087"),
                   (0.70, "#F2C0A6"), (0.84, "#FCE4D0")], x=-460, y=260)
    b.l(nb.outputs["Factor"], ramp.inputs["Factor"])
    wv = b.wave(obj, scale=(1.05 if flavor == "island" else 1.7), distortion=6.5, detail=2.0, detail_scale=1.3, x=-700, y=-40)
    rampw = b.ramp([(0.28, "#ADADAD"), (0.52, "#DDDDDD"), (0.78, "#FFFFFF")], x=-460, y=-40)
    b.l(wv.outputs["Factor"], rampw.inputs["Factor"])
    banded = b.mix(1.0, ramp.outputs["Color"], rampw.outputs["Color"], x=-160, y=200, blend="MULTIPLY")
    try:
        vor = b.n("ShaderNodeTexVoronoi", -700, -340)
        vor.feature = "DISTANCE_TO_EDGE"
        vor.inputs["Scale"].default_value = 1.25
        vor.inputs["Randomness"].default_value = 0.9
        b.l(obj, vor.inputs["Vector"])
    except Exception:
        vor = b.n("ShaderNodeTexVoronoi", -700, -340)
        vor.inputs["Scale"].default_value = 1.25
        b.l(obj, vor.inputs["Vector"])
    crackramp = b.ramp([(0.0, "#E0E0E0"), (0.045, "#606060"), (0.09, "#000000")], x=-460, y=-340)
    b.l(vor.outputs["Distance"], crackramp.inputs["Factor"])
    cracked = b.mix(crackramp.outputs["Color"], banded.outputs["Color"], "#4A241F", x=80, y=180)
    # Pointiness (Cycles): Grate heller, Spalten dunkler -> plastischere Silhouette
    geo = b.n("ShaderNodeNewGeometry", -700, 560)
    pramp = b.ramp([(0.40, "#4E241F"), (0.47, "#A8A8A8"), (0.54, "#FFFFFF")], x=-460, y=560)
    b.l(geo.outputs["Pointiness"], pramp.inputs["Factor"])
    sculpt = b.mix(1.0, cracked.outputs["Color"], pramp.outputs["Color"], x=260, y=240, blend="MULTIPLY")
    nf = b.noise(obj, scale=9.0, detail=7.0, rough=0.66, distortion=0.3, x=-700, y=-620)
    bmp1 = b.bump(nb.outputs["Factor"], strength=0.55, distance=0.55, x=80, y=-220)
    bmp2 = b.bump(nf.outputs["Factor"], strength=0.35, distance=0.16, normal=bmp1.outputs["Normal"], x=320, y=-220)
    b.principled(Roughness=0.68, **{"Base Color": sculpt.outputs["Color"], "Normal": bmp2.outputs["Normal"],
                                    "Specular IOR Level": 0.5})
    mats["Rock_Strata"] = b.mat

    # ---------------- Rock_Glow ----------------
    b = MB("Rock_Glow")
    em = b.n("ShaderNodeEmission", 500, 0)
    em.inputs["Color"].default_value = hex_rgba(HEX["cyan"])
    em.inputs["Strength"].default_value = glow_strength * 0.42
    b.l(em.outputs["Emission"], b.out.inputs["Surface"])
    mats["Rock_Glow"] = b.mat

    # ---------------- Seabed_Sand (natuerlich) ----------------
    b = MB("Seabed_Sand")
    obj = b.objco(0.12)
    n1 = b.noise(obj, scale=2.2, detail=7.0, rough=0.62, x=-700, y=240)
    r1 = b.ramp([(0.28, "#8A7A5E"), (0.44, "#BFAC8A"), (0.58, "#DCC9A6"), (0.74, "#F1E2C4")], x=-460, y=240)
    b.l(n1.outputs["Factor"], r1.inputs["Factor"])
    wv = b.wave(obj, scale=7.0, distortion=5.5, detail=2.0, detail_scale=0.9, x=-700, y=-40, bands_direction="X")
    rw = b.ramp([(0.30, "#8C8C8C"), (0.55, "#C8C8C8"), (0.80, "#FFFFFF")], x=-460, y=-40)
    b.l(wv.outputs["Factor"], rw.inputs["Factor"])
    col = b.mix(1.0, r1.outputs["Color"], rw.outputs["Color"], x=-160, y=180, blend="MULTIPLY")
    nf = b.noise(obj, scale=14.0, detail=5.0, rough=0.6, x=-700, y=-340)
    bmp = b.bump(nf.outputs["Factor"], strength=0.35, distance=0.12, x=220, y=-220)
    b.principled(Roughness=0.82, **{"Base Color": col.outputs["Color"], "Normal": bmp.outputs["Normal"]})
    mats["Seabed_Sand"] = b.mat

    # ---------------- Coral_Body ----------------
    b = MB("Coral_Body")
    obj = b.objco(coral_scale)
    n1 = b.noise(obj, scale=2.4, detail=6.0, rough=0.6, distortion=0.3, x=-700, y=200)
    r1 = b.ramp([(0.28, "#A63524"), (0.44, "#DB5E3C"), (0.58, "#F58A5F"), (0.74, "#FFC49C")], x=-460, y=200)
    b.l(n1.outputs["Factor"], r1.inputs["Factor"])
    nf = b.noise(obj, scale=9.0, detail=5.0, rough=0.62, x=-700, y=-160)
    bmp = b.bump(nf.outputs["Factor"], strength=0.4, distance=0.04, x=220, y=-200)
    b.principled(Roughness=0.46, **{"Base Color": r1.outputs["Color"], "Normal": bmp.outputs["Normal"],
                                     "Specular IOR Level": 0.55})
    mats["Coral_Body"] = b.mat

    # ---------------- Coral_Emit ----------------
    b = MB("Coral_Emit")
    obj = b.objco(coral_scale)
    n1 = b.noise(obj, scale=3.2, detail=4.0, rough=0.55, x=-700, y=100)
    r1 = b.ramp([(0.30, "#7E36CC"), (0.52, "#B45CE6"), (0.74, "#EF9CFF")], x=-460, y=100)
    b.l(n1.outputs["Factor"], r1.inputs["Factor"])
    em = b.n("ShaderNodeEmission", 500, 0)
    b.l(r1.outputs["Color"], em.inputs["Color"])
    em.inputs["Strength"].default_value = glow_strength * 0.42
    b.l(em.outputs["Emission"], b.out.inputs["Surface"])
    mats["Coral_Emit"] = b.mat

    # ---------------- Kelp ----------------
    b = MB("Kelp")
    obj = b.objco(0.5)
    n1 = b.noise(obj, scale=2.6, detail=5.0, rough=0.6, x=-700, y=180)
    r1 = b.ramp([(0.28, "#0F3F27"), (0.44, "#276C3A"), (0.58, "#55984B"), (0.76, "#A6C56A")], x=-460, y=180)
    b.l(n1.outputs["Factor"], r1.inputs["Factor"])
    bs = b.n("ShaderNodeBsdfPrincipled", 380, 160)
    bs.inputs["Roughness"].default_value = 0.38
    bs.inputs["Specular IOR Level"].default_value = 0.6
    b.l(r1.outputs["Color"], bs.inputs["Base Color"])
    tr = b.n("ShaderNodeBsdfTranslucent", 380, -140)
    tr.inputs["Color"].default_value = hex_rgba("#B4D66C")
    mixs = b.n("ShaderNodeMixShader", 640, 0)
    mixs.inputs["Fac"].default_value = 0.32
    b.l(bs.outputs["BSDF"], mixs.inputs[1])
    b.l(tr.outputs["BSDF"], mixs.inputs[2])
    b.l(mixs.outputs["Shader"], b.out.inputs["Surface"])
    mats["Kelp"] = b.mat
    return mats


def build_seabed_preview_materials(glow_strength=1.8, depth_min=-136.0, depth_max=-4.0):
    """Bathymetrie-Vorschau fuer den Seeboden: Tiefenfarbe + Sand/Fels-Detail."""
    import bpy

    def is_sock(v):
        return hasattr(v, "node") and hasattr(v, "is_linked")

    def make(name, kind):
        old = bpy.data.materials.get(name)
        if old is not None:
            bpy.data.materials.remove(old)
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        out.location = (1000, 0)
        geo = nt.nodes.new("ShaderNodeNewGeometry")
        geo.location = (-1100, 220)
        sep = nt.nodes.new("ShaderNodeSeparateXYZ")
        sep.location = (-900, 220)
        nt.links.new(geo.outputs["Position"], sep.inputs["Vector"])
        mr = nt.nodes.new("ShaderNodeMapRange")
        mr.location = (-700, 220)
        mr.inputs["From Min"].default_value = depth_min
        mr.inputs["From Max"].default_value = depth_max
        mr.clamp = True
        nt.links.new(sep.outputs["Z"], mr.inputs["Value"])
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.location = (-480, 220)
        stops = [(0.00, "#1B1444"), (0.05, "#1F1B58"), (0.27, "#1D2B70"), (0.54, "#1B4B86"),
                 (0.73, "#1D6F9E"), (0.85, "#1F93AC"), (0.905, "#2A9FB0"), (0.924, "#2FAEAF"),
                 (0.947, "#3EBDB9"), (0.966, "#7FDCC8"), (0.970, "#A6E7CF"), (0.985, "#D9EAC6"),
                 (1.00, "#F2D9AE")]
        els = ramp.color_ramp.elements
        els[0].position = stops[0][0]
        els[0].color = hex_rgba(stops[0][1])
        for pos, hx in stops[1:]:
            e = els.new(pos)
            e.color = hex_rgba(hx)
        nt.links.new(mr.outputs["Result"], ramp.inputs["Factor"])

        tc = nt.nodes.new("ShaderNodeTexCoord")
        tc.location = (-1100, -240)
        if kind == "sand":
            mp = nt.nodes.new("ShaderNodeMapping")
            mp.location = (-900, -240)
            mp.inputs["Scale"].default_value = (0.08, 0.08, 0.08)
            nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
            n1 = nt.nodes.new("ShaderNodeTexNoise")
            n1.location = (-660, -160)
            n1.inputs["Scale"].default_value = 2.4
            n1.inputs["Detail"].default_value = 8.0
            n1.inputs["Roughness"].default_value = 0.64
            nt.links.new(mp.outputs["Vector"], n1.inputs["Vector"])
            r1 = nt.nodes.new("ShaderNodeValToRGB")
            r1.location = (-430, -160)
            e = r1.color_ramp.elements
            e[0].position = 0.30
            e[0].color = hex_rgba("#A8A8A8")
            e[1].position = 0.72
            e[1].color = hex_rgba("#FFFFFF")
            nt.links.new(n1.outputs["Factor"], r1.inputs["Factor"])
            wv = nt.nodes.new("ShaderNodeTexWave")
            wv.location = (-900, -460)
            wv.wave_type = "BANDS"
            wv.bands_direction = "X"
            wv.inputs["Scale"].default_value = 5.0
            wv.inputs["Distortion"].default_value = 5.5
            wv.inputs["Detail"].default_value = 2.0
            nt.links.new(mp.outputs["Vector"], wv.inputs["Vector"])
            rw = nt.nodes.new("ShaderNodeValToRGB")
            rw.location = (-660, -460)
            ew = rw.color_ramp.elements
            ew[0].position = 0.30
            ew[0].color = hex_rgba("#B8B8B8")
            ew[1].position = 0.78
            ew[1].color = hex_rgba("#FFFFFF")
            nt.links.new(wv.outputs["Factor"], rw.inputs["Factor"])
            m1 = nt.nodes.new("ShaderNodeMixRGB")
            m1.location = (-180, -320)
            m1.blend_type = "MULTIPLY"
            m1.inputs["Factor"].default_value = 0.85
            nt.links.new(ramp.outputs["Color"], m1.inputs["Color1"])
            nt.links.new(r1.outputs["Color"], m1.inputs["Color2"])
            m2 = nt.nodes.new("ShaderNodeMixRGB")
            m2.location = (40, -320)
            m2.blend_type = "MULTIPLY"
            m2.inputs["Factor"].default_value = 0.5
            nt.links.new(m1.outputs["Color"], m2.inputs["Color1"])
            nt.links.new(rw.outputs["Color"], m2.inputs["Color2"])
            nf = nt.nodes.new("ShaderNodeTexNoise")
            nf.location = (-660, -740)
            nf.inputs["Scale"].default_value = 12.0
            nf.inputs["Detail"].default_value = 5.0
            nt.links.new(mp.outputs["Vector"], nf.inputs["Vector"])
            bmp = nt.nodes.new("ShaderNodeBump")
            bmp.location = (-160, -740)
            bmp.inputs["Strength"].default_value = 0.45
            bmp.inputs["Distance"].default_value = 0.5
            nt.links.new(nf.outputs["Factor"], bmp.inputs["Height"])
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            bsdf.location = (420, 0)
            bsdf.inputs["Roughness"].default_value = 0.7
            nt.links.new(m2.outputs["Color"], bsdf.inputs["Base Color"])
            nt.links.new(bmp.outputs["Normal"], bsdf.inputs["Normal"])
            nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        else:
            mp = nt.nodes.new("ShaderNodeMapping")
            mp.location = (-900, -240)
            mp.inputs["Scale"].default_value = (0.16, 0.16, 0.16)
            nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
            n1 = nt.nodes.new("ShaderNodeTexNoise")
            n1.location = (-660, -160)
            n1.inputs["Scale"].default_value = 2.2
            n1.inputs["Detail"].default_value = 9.0
            n1.inputs["Roughness"].default_value = 0.64
            n1.inputs["Distortion"].default_value = 0.5
            nt.links.new(mp.outputs["Vector"], n1.inputs["Vector"])
            r1 = nt.nodes.new("ShaderNodeValToRGB")
            r1.location = (-430, -160)
            e = r1.color_ramp.elements
            e[0].position = 0.28
            e[0].color = hex_rgba("#7A4136")
            e[1].position = 0.74
            e[1].color = hex_rgba("#F8D2B6")
            nt.links.new(n1.outputs["Factor"], r1.inputs["Factor"])
            wv = nt.nodes.new("ShaderNodeTexWave")
            wv.location = (-900, -460)
            wv.wave_type = "BANDS"
            wv.bands_direction = "Z"
            wv.inputs["Scale"].default_value = 1.4
            wv.inputs["Distortion"].default_value = 5.0
            wv.inputs["Detail"].default_value = 2.0
            nt.links.new(mp.outputs["Vector"], wv.inputs["Vector"])
            rw = nt.nodes.new("ShaderNodeValToRGB")
            rw.location = (-660, -460)
            ew = rw.color_ramp.elements
            ew[0].position = 0.28
            ew[0].color = hex_rgba("#909090")
            ew[1].position = 0.76
            ew[1].color = hex_rgba("#FFFFFF")
            nt.links.new(wv.outputs["Factor"], rw.inputs["Factor"])
            m1 = nt.nodes.new("ShaderNodeMixRGB")
            m1.location = (-180, -200)
            m1.blend_type = "MULTIPLY"
            m1.inputs["Factor"].default_value = 0.9
            nt.links.new(r1.outputs["Color"], m1.inputs["Color1"])
            nt.links.new(rw.outputs["Color"], m1.inputs["Color2"])
            m2 = nt.nodes.new("ShaderNodeMixRGB")
            m2.location = (60, 80)
            m2.blend_type = "OVERLAY"
            m2.inputs["Factor"].default_value = 0.62
            nt.links.new(ramp.outputs["Color"], m2.inputs["Color1"])
            nt.links.new(m1.outputs["Color"], m2.inputs["Color2"])
            nf = nt.nodes.new("ShaderNodeTexNoise")
            nf.location = (-660, -740)
            nf.inputs["Scale"].default_value = 8.0
            nf.inputs["Detail"].default_value = 6.0
            nt.links.new(mp.outputs["Vector"], nf.inputs["Vector"])
            bmp = nt.nodes.new("ShaderNodeBump")
            bmp.location = (-160, -740)
            bmp.inputs["Strength"].default_value = 0.6
            bmp.inputs["Distance"].default_value = 0.6
            nt.links.new(nf.outputs["Factor"], bmp.inputs["Height"])
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            bsdf.location = (420, 0)
            bsdf.inputs["Roughness"].default_value = 0.62
            nt.links.new(m2.outputs["Color"], bsdf.inputs["Base Color"])
            nt.links.new(bmp.outputs["Normal"], bsdf.inputs["Normal"])
            nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        return mat

    mats = {"Seabed_Sand": make("Seabed_Sand", "sand"), "Rock_Strata": make("Rock_Strata", "rock")}
    # Rock_Glow als Emission
    old = bpy.data.materials.get("Rock_Glow")
    if old is not None:
        bpy.data.materials.remove(old)
    g = bpy.data.materials.new("Rock_Glow")
    g.use_nodes = True
    nt = g.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = hex_rgba(HEX["cyan"])
    em.inputs["Strength"].default_value = glow_strength
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    mats["Rock_Glow"] = g
    return mats


# ============================================================================
# 5. Blender-Objekte, Export, Vorschau-Szenen
# ============================================================================

def clear_scene():
    import bpy
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_blender_object(name, mb, sharp_angle_deg=38.0, collection=None, location=(0.0, 0.0, 0.0)):
    """Erzeugt aus einem MeshBuilder ein Blender-Objekt (smooth + Sharp-Edges + UVs)."""
    import bpy
    import bmesh
    me = bpy.data.meshes.new(name + "_mesh")
    me.from_pydata(mb.verts, [], mb.faces)
    me.update()
    names = []
    for m in mb.face_mats:
        if m not in names:
            names.append(m)
    for m in names:
        me.materials.append(get_export_material(m))
    midx = {m: i for i, m in enumerate(names)}
    me.polygons.foreach_set("material_index", [midx[m] for m in mb.face_mats])
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    uvl = me.uv_layers.new(name="UVMap")
    loops = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", loops)
    uv = np.asarray(mb.uvs, dtype=np.float32)[loops]
    uvl.data.foreach_set("uv", uv.ravel())
    # Sharp-Edges anhand des Flaechenwinkels markieren
    bm = bmesh.new()
    bm.from_mesh(me)
    for f in bm.faces:
        f.smooth = True
    thr = math.radians(sharp_angle_deg)
    for e in bm.edges:
        if len(e.link_faces) == 2:
            try:
                ang = e.calc_face_angle(0.0)
            except Exception:
                ang = 0.0
            if ang > thr:
                e.smooth = False
    bm.to_mesh(me)
    bm.free()
    me.update()
    ob = bpy.data.objects.new(name, me)
    (collection or bpy.context.scene.collection).objects.link(ob)
    ob.location = location
    return ob


def ensure_collection(name):
    import bpy
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(col)
    return col


def export_glb(ob, filepath, extra_objects=None):
    """Exportiert ein Objekt (an seinem Ursprung) als GLB mit Y-up."""
    import bpy
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    bpy.ops.object.select_all(action="DESELECT")
    ob.select_set(True)
    if extra_objects:
        for o in extra_objects:
            o.select_set(True)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.export_scene.gltf(
        filepath=filepath, export_format="GLB", use_selection=True, export_apply=True,
        export_yup=True, export_cameras=False, export_lights=False, export_animations=False,
        export_texcoords=True, export_normals=True, export_materials="EXPORT",
    )


def setup_cycles(res=(1400, 800), samples=64, exposure=0.0, view_look="AgX - Medium High Contrast",
                 max_bounces=6, transparent=False):
    import bpy
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = samples
    sc.cycles.use_denoising = True
    try:
        sc.cycles.denoiser = "OPENIMAGEDENOISE"
    except Exception:
        pass
    sc.cycles.adaptive_threshold = 0.04
    sc.cycles.adaptive_min_samples = 8
    sc.cycles.max_bounces = max_bounces
    sc.cycles.glossy_bounces = max(3, max_bounces - 1)
    sc.cycles.transmission_bounces = 4
    sc.cycles.volume_bounces = 0
    sc.cycles.caustics_reflective = False
    sc.cycles.caustics_refractive = False
    sc.render.resolution_x, sc.render.resolution_y = res
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGB"
    sc.render.film_transparent = transparent
    sc.render.threads_mode = "AUTO"
    sc.view_settings.view_transform = "AgX"
    try:
        sc.view_settings.look = view_look
    except Exception:
        sc.view_settings.look = "None"
    sc.view_settings.exposure = exposure
    return sc


def setup_world(stops, strength=1.0, lo=-0.12, hi=0.72, sun_glow=None):
    """Gradient-Welthintergrund; optional Sonnenglanz in Richtung sun_glow['dir']."""
    import bpy
    from mathutils import Vector
    sc = bpy.context.scene
    w = bpy.data.worlds.get("PreviewWorld")
    if w is None:
        w = bpy.data.worlds.new("PreviewWorld")
    sc.world = w
    w.use_nodes = True
    nt = w.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    out.location = (900, 0)
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.location = (680, 0)
    bg.inputs["Strength"].default_value = strength
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.location = (-1100, 0)
    norm = nt.nodes.new("ShaderNodeVectorMath")
    norm.operation = "NORMALIZE"
    norm.location = (-920, 0)
    nt.links.new(tc.outputs["Generated"], norm.inputs[0])
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (-740, 140)
    nt.links.new(norm.outputs["Vector"], sep.inputs["Vector"])
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.location = (-560, 140)
    mr.inputs["From Min"].default_value = lo
    mr.inputs["From Max"].default_value = hi
    mr.clamp = True
    nt.links.new(sep.outputs["Z"], mr.inputs["Value"])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.location = (-360, 140)
    els = ramp.color_ramp.elements
    els[0].position = stops[0][0]
    els[0].color = hex_rgba(stops[0][1])
    for pos, hx in stops[1:]:
        e = els.new(pos)
        e.color = hex_rgba(hx)
    nt.links.new(mr.outputs["Result"], ramp.inputs["Factor"])
    col_out = ramp.outputs["Color"]
    if sun_glow:
        d = Vector(sun_glow["dir"]).normalized()
        dot = nt.nodes.new("ShaderNodeVectorMath")
        dot.operation = "DOT_PRODUCT"
        dot.location = (-740, -160)
        dot.inputs[1].default_value = (d.x, d.y, d.z)
        nt.links.new(norm.outputs["Vector"], dot.inputs[0])
        mx = nt.nodes.new("ShaderNodeMath")
        mx.operation = "MAXIMUM"
        mx.location = (-560, -160)
        mx.inputs[1].default_value = 0.0
        nt.links.new(dot.outputs["Value"], mx.inputs[0])
        pw = nt.nodes.new("ShaderNodeMath")
        pw.operation = "POWER"
        pw.location = (-380, -160)
        pw.inputs[1].default_value = float(sun_glow.get("power", 6.0))
        nt.links.new(mx.outputs[0], pw.inputs[0])
        mu = nt.nodes.new("ShaderNodeMath")
        mu.operation = "MULTIPLY"
        mu.location = (-200, -160)
        mu.inputs[1].default_value = float(sun_glow.get("amount", 0.9))
        mu.use_clamp = True
        nt.links.new(pw.outputs[0], mu.inputs[0])
        mix1 = nt.nodes.new("ShaderNodeMixRGB")
        mix1.blend_type = "MIX"
        mix1.location = (60, 80)
        nt.links.new(mu.outputs[0], mix1.inputs["Factor"])
        nt.links.new(col_out, mix1.inputs["Color1"])
        mix1.inputs["Color2"].default_value = hex_rgba(sun_glow.get("color", "#FFD9A8"))
        # breiter Horizontschein
        m2 = nt.nodes.new("ShaderNodeMath")
        m2.operation = "MULTIPLY"
        m2.location = (-380, -360)
        m2.inputs[1].default_value = float(sun_glow.get("wide", 0.25))
        m2.use_clamp = True
        nt.links.new(mx.outputs[0], m2.inputs[0])
        mix2 = nt.nodes.new("ShaderNodeMixRGB")
        mix2.blend_type = "MIX"
        mix2.location = (260, 80)
        nt.links.new(m2.outputs[0], mix2.inputs["Factor"])
        nt.links.new(mix1.outputs["Color"], mix2.inputs["Color1"])
        mix2.inputs["Color2"].default_value = hex_rgba(sun_glow.get("wide_color", "#FFE4C0"))
        col_out = mix2.outputs["Color"]
    nt.links.new(col_out, bg.inputs["Color"])
    return w


def add_sun(direction, strength=4.0, color="#FFD6A8", angle_deg=2.5, name="Sun"):
    import bpy
    from mathutils import Vector
    ld = bpy.data.lights.new(name, "SUN")
    ld.energy = strength
    ld.color = hex_rgb(color)
    ld.angle = math.radians(angle_deg)
    ob = bpy.data.objects.new(name, ld)
    bpy.context.scene.collection.objects.link(ob)
    d = Vector(direction).normalized()
    ob.rotation_euler = d.to_track_quat("Z", "Y").to_euler()
    return ob


def add_area_light(loc, target, energy=2000.0, size=20.0, color="#FFFFFF", name="Fill"):
    import bpy
    from mathutils import Vector
    ld = bpy.data.lights.new(name, "AREA")
    ld.energy = energy
    ld.color = hex_rgb(color)
    ld.size = size
    ob = bpy.data.objects.new(name, ld)
    bpy.context.scene.collection.objects.link(ob)
    ob.location = loc
    ob.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    ob.visible_glossy = False
    return ob


def add_camera(loc, target, lens=35.0, name="Cam", ortho_scale=None, dof=None, fstop=8.0):
    import bpy
    from mathutils import Vector
    cd = bpy.data.cameras.new(name)
    cd.lens = lens
    cd.sensor_width = 36.0
    cd.clip_start = 0.2
    cd.clip_end = 8000.0
    if ortho_scale is not None:
        cd.type = "ORTHO"
        cd.ortho_scale = ortho_scale
    if dof is not None:
        cd.dof.use_dof = True
        cd.dof.focus_distance = dof
        cd.dof.aperture_fstop = fstop
    ob = bpy.data.objects.new(name, cd)
    bpy.context.scene.collection.objects.link(ob)
    ob.location = loc
    ob.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.camera = ob
    return ob


def add_water_plane(z=0.0, size=7000.0, color="#0A3B46", ripple=0.16):
    """Glänzende Wasserflaeche fuer Vorschauen (nur Cycles)."""
    import bpy
    me = bpy.data.meshes.new("Water")
    h = size * 0.5
    me.from_pydata([(-h, -h, 0.0), (h, -h, 0.0), (h, h, 0.0), (-h, h, 0.0)], [], [(0, 1, 2, 3)])
    me.update()
    ob = bpy.data.objects.new("Water", me)
    bpy.context.scene.collection.objects.link(ob)
    ob.location = (0.0, 0.0, z)
    mat = bpy.data.materials.new("PreviewWater")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bs = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bs.inputs["Base Color"].default_value = hex_rgba(color)
    bs.inputs["Roughness"].default_value = 0.055
    bs.inputs["IOR"].default_value = 1.33
    bs.inputs["Specular IOR Level"].default_value = 0.8
    bs.inputs["Coat Weight"].default_value = 0.25
    bs.inputs["Coat Roughness"].default_value = 0.04
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (0.035, 0.035, 0.035)
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    n1 = nt.nodes.new("ShaderNodeTexNoise")
    n1.inputs["Scale"].default_value = 3.5
    n1.inputs["Detail"].default_value = 6.0
    n1.inputs["Roughness"].default_value = 0.6
    nt.links.new(mp.outputs["Vector"], n1.inputs["Vector"])
    n2 = nt.nodes.new("ShaderNodeTexNoise")
    n2.inputs["Scale"].default_value = 11.0
    n2.inputs["Detail"].default_value = 4.0
    nt.links.new(mp.outputs["Vector"], n2.inputs["Vector"])
    b1 = nt.nodes.new("ShaderNodeBump")
    b1.inputs["Strength"].default_value = ripple
    b1.inputs["Distance"].default_value = 1.0
    nt.links.new(n1.outputs["Factor"], b1.inputs["Height"])
    b2 = nt.nodes.new("ShaderNodeBump")
    b2.inputs["Strength"].default_value = ripple * 0.55
    b2.inputs["Distance"].default_value = 0.5
    nt.links.new(n2.outputs["Factor"], b2.inputs["Height"])
    nt.links.new(b1.outputs["Normal"], b2.inputs["Normal"])
    nt.links.new(b2.outputs["Normal"], bs.inputs["Normal"])
    nt.links.new(bs.outputs["BSDF"], out.inputs["Surface"])
    me.materials.append(mat)
    return ob


def import_glb(filepath, at=(0.0, 0.0, 0.0), rot_z_deg=0.0, scale=1.0):
    """Importiert ein GLB; liefert Liste der importierten Mesh-Objekte."""
    import bpy
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=filepath)
    new = [o for o in bpy.data.objects if o not in before]
    roots = [o for o in new if o.parent is None]
    for r in roots:
        r.location = (r.location.x + at[0], r.location.y + at[1], r.location.z + at[2])
        r.rotation_euler.z += math.radians(rot_z_deg)
        r.scale = (r.scale.x * scale, r.scale.y * scale, r.scale.z * scale)
    return [o for o in new if o.type == "MESH"]


def assign_preview_materials(objs, mats):
    """Ersetzt GLB-Materialien durch die Vorschau-Materialien (nach kanonischem Namen)."""
    for o in objs:
        if o.type != "MESH":
            continue
        for slot in o.material_slots:
            m = slot.material
            if m is None:
                continue
            base = m.name.split(".")[0]
            if base in mats:
                slot.material = mats[base]
            else:
                for key in mats:
                    if m.name.startswith(key):
                        slot.material = mats[key]
                        break


def render_to(path, raw=True):
    import bpy
    sc = bpy.context.scene
    os.makedirs(os.path.dirname(path), exist_ok=True)
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)
    print("[render] %s" % path)


def _raw_path(tag):
    os.makedirs(TMP_RENDER_DIR, exist_ok=True)
    return os.path.join(TMP_RENDER_DIR, tag + ".png")


def render_preview(tag, final=True, res=(1400, 800), samples=64, exposure=0.0):
    """Rendert die aktuelle Szene nach TMP_RENDER_DIR/<tag>.png und optional final."""
    import bpy
    raw = _raw_path(tag)
    sc = setup_cycles(res=res, samples=samples, exposure=exposure)
    sc.render.filepath = raw
    bpy.ops.render.render(write_still=True)
    print("[render] %s" % raw)
    if final:
        import shutil
        dst = os.path.join(PREVIEW_DIR, tag + ".png")
        shutil.copyfile(raw, dst)
        print("[preview] %s" % dst)


DEFAULT_SKY = [
    (0.00, "#1A4658"), (0.05, "#D9A078"), (0.11, "#FFD3A0"), (0.20, "#F7DCB8"),
    (0.32, "#A9D8D6"), (0.48, "#62BDD2"), (0.68, "#3388AC"), (0.86, "#216B92"), (1.0, "#185478"),
]


# ============================================================================
# 6. Seeboden (Godot-Koordinaten; Blender = (x, -z_godot, y))
# ============================================================================

def _axis_list(start, end, step, fines=None):
    """Eindimensionale Gitterliste; fines = Liste (a, b, feinschritt) feinerer Bereiche."""
    fines = sorted(fines or [], key=lambda f: f[0])
    pts = [start]
    cur = start
    for (a, b, fs) in fines:
        a = max(a, cur)
        b = min(b, end)
        if b <= a + 1e-9:
            continue
        if a > cur + 1e-9:
            n = max(1, int(round((a - cur) / step)))
            pts.extend(list(np.linspace(cur, a, n + 1)[1:]))
        nf = max(1, int(round((b - a) / fs)))
        pts.extend(list(np.linspace(a, b, nf + 1)[1:]))
        cur = b
    if cur < end - 1e-9:
        n = max(1, int(round((end - cur) / step)))
        pts.extend(list(np.linspace(cur, end, n + 1)[1:]))
    return np.array(pts, dtype=float)


def seabed_axes():
    """Visuelles Gitter: ca. 5,2 m Basis, 2,5 m im Tiefenauge-Bereich."""
    xs = _axis_list(SEABED_MIN_X, SEABED_MAX_X, 5.2, fines=[(0.0, 110.0, 2.5)])
    zs = _axis_list(SEABED_MIN_Z, SEABED_MAX_Z, 5.2, fines=[(-330.0, -220.0, 2.5)])
    return xs, zs


def seabed_collision_axes():
    """Kollisionsgitter: 32 m Basis, 5 m im Schacht, 12 m im Graben/Korridor G3-G4-G5."""
    xs = _axis_list(SEABED_MIN_X, SEABED_MAX_X, 32.0, fines=[(0.0, 110.0, 5.0), (140.0, 380.0, 12.0)])
    zs = _axis_list(SEABED_MIN_Z, SEABED_MAX_Z, 32.0, fines=[(-330.0, -220.0, 5.0), (-220.0, 30.0, 12.0)])
    return xs, zs


# Tiefenprofil des Tiefenauges (r_eff -> Tiefe unter Basisniveau -14 m)
_SHAFT_CTRL = [
    (0.0, 116.0), (28.0, 116.0), (29.6, 111.0), (31.0, 100.0), (32.6, 89.0), (34.0, 85.0),
    (35.4, 83.0), (36.8, 76.0), (38.6, 62.0), (40.4, 53.5), (41.6, 51.2), (43.2, 50.2),
    (44.8, 43.0), (46.4, 31.0), (48.2, 23.6), (50.2, 21.8), (52.0, 21.0), (53.6, 12.0),
    (55.0, 0.0), (70.0, 0.0),
]
# Graben G4: breite trichterfoermige Senke, Kern r<=54 m auf -40 m, Rand bei r ~ 100 m
_TRENCH_CTRL = [
    (0.0, 26.0), (54.0, 26.0), (57.0, 23.0), (60.0, 20.0), (64.0, 17.8), (68.0, 17.0),
    (71.0, 16.6), (75.0, 13.6), (79.0, 9.6), (83.0, 8.2), (87.0, 7.4), (92.0, 4.2),
    (96.0, 2.0), (100.0, 0.0), (120.0, 0.0),
]

# Tauchkorridor G3 -> G4 -> G5 (Polyline, Godot-Koordinaten) fuer das Abtauchen auf -18 m
ROUTE_G3_G5 = [(330.0, 0.0), (315.0, -95.0), (270.0, -165.0), (190.0, -212.0), (100.0, -230.0)]
ROUTE_S = [0.0, 96.18, 179.40, 272.19, 363.99]
CORRIDOR_S = [0.0, 50.0, 90.0, 120.0, 150.0, 180.0, 215.0, 250.0, 280.0, 300.0, 320.0, 335.0, 348.0, 360.0, 380.0]
CORRIDOR_Y = [-14.0, -14.8, -18.5, -23.0, -25.5, -40.0, -29.0, -25.0, -22.5, -19.5, -14.5, -10.5, -8.3, -7.7, -7.5]


def route_coords(x, z):
    """Kuerzester Abstand d und Bogenlaenge s entlang der Polyline G3 -> G4 -> G5."""
    x = np.asarray(x, dtype=float)
    z = np.asarray(z, dtype=float)
    shape = np.broadcast(x, z).shape
    dmin = np.full(shape, 1e9)
    smin = np.zeros(shape)
    for k in range(len(ROUTE_G3_G5) - 1):
        ax, az = ROUTE_G3_G5[k]
        bx, bz = ROUTE_G3_G5[k + 1]
        vx, vz = bx - ax, bz - az
        L2 = vx * vx + vz * vz
        t = np.clip(((x - ax) * vx + (z - az) * vz) / L2, 0.0, 1.0)
        d = np.hypot(x - (ax + t * vx), z - (az + t * vz))
        m = d < dmin
        dmin = np.where(m, d, dmin)
        smin = np.where(m, ROUTE_S[k] + t * math.sqrt(L2), smin)
    return dmin, smin


def seabed_height(x, z):
    """Seebodenhoehe in Godot-Koordinaten (y) fuer Arrays x, z."""
    x = np.asarray(x, dtype=float)
    z = np.asarray(z, dtype=float)
    # --- Flache Korallenzone bei G5: Anhebung auf ca. -6,8 m, weich
    dxs = x - SHELF_CENTER[0]
    dzs = z - SHELF_CENTER[1]
    ths = np.arctan2(dzs, dxs)
    rs = np.hypot(dxs, dzs) * (1.0 + 0.10 * np.sin(2.0 * ths + 0.8) + 0.06 * np.sin(3.0 * ths + 2.1))
    shelf = smoothstep(SHELF_R, 30.0, rs)
    # --- Dünen / Riffmodulation (±2 m; auf der flachen Scholle gedämpft)
    dune_raw = (1.75 * fbm2(x * 0.017 + 3.1, z * 0.017 - 1.7, seed=401, octaves=3)
                + 0.55 * fbm2(x * 0.055, z * 0.055, seed=402, octaves=2))
    dune = dune_raw * (1.0 - 0.74 * shelf)
    base = SEABED_BASE_Y + dune
    base = base + 7.1 * shelf
    base = base + shelf * (0.70 * ridged2(x * 0.045 + 2.0, z * 0.045, seed=411, octaves=2) - 0.30)
    base = base + shelf * 0.25 * fbm2(x * 0.11, z * 0.11, seed=412, octaves=2)

    # --- Tiefenauge (55, -275): Schacht mit terrassierten Waenden, Boden -130 m
    dx = x - SHAFT_CENTER[0]
    dz = z - SHAFT_CENTER[1]
    r = np.hypot(dx, dz)
    th = np.arctan2(dz, dx)
    wob = (1.6 * np.sin(2.0 * th + 0.7) + 1.2 * np.sin(3.0 * th + 2.2) + 0.7 * np.sin(5.0 * th + 0.3))
    r_eff = r + wob * smoothstep(29.0, 42.0, r)
    d = pchip([c[0] for c in _SHAFT_CTRL], [c[1] for c in _SHAFT_CTRL], r_eff)
    wall = smoothstep(27.0, 32.0, r_eff) * (1.0 - smoothstep(53.0, 57.0, r_eff))
    d = d + wall * (1.5 * fbm2(th * 1.3 + 1.0, r_eff * 0.16, seed=421, octaves=2))
    d = d + wall * 0.9 * (ridged2(np.cos(th) * 2.2 + 1.0, np.sin(th) * 2.2 + d * 0.06, seed=422, octaves=2) - 0.45)
    floor_w = 1.0 - smoothstep(23.0, 28.0, r_eff)
    d = d + floor_w * 0.85 * fbm2(x * 0.09, z * 0.09, seed=423, octaves=2)
    y_shaft = SEABED_BASE_Y - d
    w_s = 1.0 - smoothstep(58.0, 64.0, r)
    h = base + (y_shaft - base) * w_s

    # --- Graben G4 (270, -165): breite Senke, Kern r<=54 m auf -40 m, Rand r ~ 100 m
    dxt = x - TRENCH_CENTER[0]
    dzt = z - TRENCH_CENTER[1]
    rt = np.hypot(dxt, dzt)
    tht = np.arctan2(dzt, dxt)
    wobt = 3.5 * np.sin(2.0 * tht + 1.4) + 2.5 * np.sin(3.0 * tht + 0.2)
    rt_eff = rt + wobt * smoothstep(54.0, 76.0, rt)
    dt = pchip([c[0] for c in _TRENCH_CTRL], [c[1] for c in _TRENCH_CTRL], rt_eff)
    wallt = smoothstep(55.0, 64.0, rt_eff) * (1.0 - smoothstep(88.0, 100.0, rt_eff))
    dt = dt + wallt * (2.1 * fbm2(tht * 1.5 + 2.0, rt_eff * 0.11, seed=431, octaves=2))
    dt = dt + wallt * 1.2 * (ridged2(np.cos(tht) * 2.4 + 2.0, np.sin(tht) * 2.4 + dt * 0.07, seed=432, octaves=2) - 0.45)
    flt = 1.0 - smoothstep(46.0, 54.0, rt_eff)
    dt = dt + flt * 0.65 * fbm2(x * 0.08, z * 0.08, seed=433, octaves=2)
    y_trench = SEABED_BASE_Y - dt
    w_t = 1.0 - smoothstep(100.0, 112.0, rt)
    h = h + (y_trench - h) * w_t

    # --- Tauchkorridor G3 -> G4 -> G5: durchgehend tiefes Becken unter der Strecke,
    #     damit das Boot rechtzeitig auf -18 m abtauchen kann (ca. -22 bis -25 m), und
    #     sanfte Ausleitung in die Korallenzone kurz vor G5.
    dmin, smin = route_coords(x, z)
    T_corr = pchip(CORRIDOR_S, CORRIDOR_Y, smin)
    wc = (1.0 - smoothstep(34.0, 56.0, dmin)) * (1.0 - smoothstep(322.0, 352.0, smin))
    h = h + (np.minimum(h, T_corr) - h) * wc
    return h


def _seabed_mat_fn(xc, yc, zc, ny, ylo=None, yhi=None):
    rs = np.hypot(xc - SHAFT_CENTER[0], zc - SHAFT_CENTER[1])
    rt = np.hypot(xc - TRENCH_CENTER[0], zc - TRENCH_CENTER[1])
    rock = ((rs > 24.0) & (rs < 56.5) & (yc < -18.5)) | ((rt < 101.0) & (yc < -17.5)) | (ny < 0.52)
    mat = np.where(rock, "Rock_Strata", "Seabed_Sand")
    # Glutadern im Schacht: nur Zellen mit geringer Hoehenspanne (Terrassen),
    # damit die Adern als duenne Ringe auf den Terrassen liegen (sparsam).
    th = np.arctan2(zc - SHAFT_CENTER[1], xc - SHAFT_CENTER[0])
    glow = np.zeros(rock.shape, dtype=bool)
    if ylo is None:
        ylo = yc - 20.0
        yhi = yc + 20.0
    low_span = (yhi - ylo) < 5.6
    for a0, arc, lvl, w in [(0.80, 0.62, -37.0, 2.4), (2.90, 0.50, -66.8, 2.4), (4.75, 0.55, -98.8, 3.0),
                            (5.90, 0.34, -37.0, 2.2), (1.90, 0.40, -66.8, 2.2), (3.95, 0.32, -98.8, 2.8)]:
        arc_mask = np.abs(angdiff(th, a0 + 0.45 * np.sin(2.0 * th + a0))) < arc
        glow |= rock & low_span & (np.abs(yc - lvl) < w) & arc_mask & (rs > 28.5) & (rs < 56.0)
    # Glutadern auf den Terrassen des Grabens (sparsam)
    tht = np.arctan2(zc - TRENCH_CENTER[1], xc - TRENCH_CENTER[0])
    for a0, arc, lvl, w in [(0.55, 0.42, -30.8, 2.4), (2.60, 0.36, -22.0, 2.2), (4.35, 0.40, -30.8, 2.4)]:
        arc_mask = np.abs(angdiff(tht, a0 + 0.4 * np.sin(2.0 * tht + a0))) < arc
        glow |= rock & low_span & (np.abs(yc - lvl) < w) & arc_mask & (rt > 56.0) & (rt < 99.0)
    mat = np.where(glow, "Rock_Glow", mat)
    return mat


def eth_lvl(ph, th0):
    """Terrassenhoehe (y) der Schachtkante in der Naehe von ph."""
    return {0.4: -35.5, 2.3: -65.5, 4.2: -96.5}.get(ph, -35.5)


def _build_grid_surface(xs, zs, hfunc, mat_fn=None, mat_default="Seabed_Sand", uv_scale=10.0):
    """Baut eine Heightfield-Oberflaeche in Godot-Koordinaten (Blender: x,-z,y)."""
    X, Z = np.meshgrid(xs, zs)
    Y = hfunc(X, Z)
    nx, nz = len(xs), len(zs)
    mb = MeshBuilder()
    for j in range(nz):
        for i in range(nx):
            mb.add_vert((X[j, i], -Z[j, i], Y[j, i]), (X[j, i] / uv_scale, Z[j, i] / uv_scale))
    idx = np.arange(nz * nx).reshape(nz, nx)
    dYdx = np.gradient(Y, xs, axis=1)
    dYdz = np.gradient(Y, zs, axis=0)
    ny = 1.0 / np.sqrt(1.0 + dYdx ** 2 + dYdz ** 2)
    xc = 0.25 * (X[:-1, :-1] + X[1:, :-1] + X[1:, 1:] + X[:-1, 1:])
    zc = 0.25 * (Z[:-1, :-1] + Z[1:, :-1] + Z[1:, 1:] + Z[:-1, 1:])
    yc = 0.25 * (Y[:-1, :-1] + Y[1:, :-1] + Y[1:, 1:] + Y[:-1, 1:])
    nyc = 0.25 * (ny[:-1, :-1] + ny[1:, :-1] + ny[1:, 1:] + ny[:-1, 1:])
    ylo = np.minimum.reduce([Y[:-1, :-1], Y[1:, :-1], Y[1:, 1:], Y[:-1, 1:]])
    yhi = np.maximum.reduce([Y[:-1, :-1], Y[1:, :-1], Y[1:, 1:], Y[:-1, 1:]])
    if mat_fn is not None:
        mats = mat_fn(xc, yc, zc, nyc, ylo, yhi)
    else:
        mats = np.full(xc.shape, mat_default, dtype=object)
    for j in range(nz - 1):
        for i in range(nx - 1):
            a = int(idx[j, i]); b = int(idx[j + 1, i]); c = int(idx[j + 1, i + 1]); d = int(idx[j, i + 1])
            mb.add_face((a, b, c, d), str(mats[j, i]))
    return mb, Y, X, Z


def build_seabed():
    xs, zs = seabed_axes()
    mb, Y, X, Z = _build_grid_surface(xs, zs, seabed_height, _seabed_mat_fn)
    return mb


def build_seabed_collision():
    xs, zs = seabed_collision_axes()
    mb, Y, X, Z = _build_grid_surface(xs, zs, seabed_height, None, "Seabed_Sand")
    return mb


# ============================================================================
# 7. Inseln (Godot-Koordinaten; Zentrum im Ursprung, +Y oben)
# ============================================================================

# Gipfel-/Fels-Positionen in normierten Ellipsen-Koordinaten (u, v): Welt = (u*ax, v*az).
ISLAND_SPECS = {
    "island_center": dict(
        target=(170.0, 110.0), hp0=12.0, cliff_amp=1.5, plateau=(10.2, 13.8), max_h=22.0,
        coast_amp=(0.10, 0.065, 0.045, 0.025), coast_ph=(0.3, 1.7, 3.1, 4.6), coast_low=(0.06, 1.1),
        coast_rot=0.35, seed=501, ntheta=96, crag_rise=5.0,
        pad=dict(cx=0.0, cz=0.0, r=27.0, h=12.0),
        peaks=[dict(u=0.34, v=-0.56, A=1.0, ru=0.36, rv=0.32, rot=0.7),
               dict(u=-0.46, v=0.34, A=0.55, ru=0.30, rv=0.28, rot=-0.4)],
        crags=[
            dict(u=0.34, v=-0.56, top=22.0, R=4.6, m=6, q=1, lean=(0.5, -0.3), k=4),
            dict(u=0.34, v=-0.56, ox=5.2, oz=3.0, top=20.2, R=3.6, m=5, q=1, lean=(0.6, 0.2), k=3),
            dict(u=0.34, v=-0.56, ox=-4.6, oz=1.6, top=18.9, R=3.2, m=5, q=3, lean=(-0.5, 0.3), k=3),
            dict(u=0.34, v=-0.56, ox=1.2, oz=-4.2, top=17.6, R=2.8, m=6, q=3, lean=(0.2, -0.6), k=3),
            dict(u=-0.46, v=0.34, top=17.4, R=3.6, m=5, q=2, lean=(-0.4, 0.4), k=3),
            dict(u=-0.46, v=0.34, ox=3.4, oz=2.4, top=15.6, R=2.7, m=6, q=1, lean=(0.3, 0.4), k=3),
        ],
        buttresses=[
            dict(a=-1.25, rel=0.96, top=17.2, R=4.2, m=5, q=1, lean=(0.4, 0.2), k=3),
            dict(a=0.42, rel=0.95, top=15.8, R=3.8, m=6, q=2, lean=(-0.3, 0.3), k=3),
            dict(a=2.25, rel=0.96, top=18.4, R=4.6, m=6, q=3, lean=(0.2, 0.5), k=3),
            dict(a=3.55, rel=0.95, top=16.0, R=4.0, m=5, q=2, lean=(0.3, -0.3), k=3),
            dict(a=4.75, rel=0.96, top=17.5, R=4.4, m=7, q=1, lean=(-0.4, -0.2), k=3),
        ],
        veins=[dict(a=0.42, w=0.075, t0=1.6, t1=8.6), dict(a=2.25, w=0.07, t0=2.0, t1=9.0, wob=0.12),
               dict(a=3.55, w=0.075, t0=1.8, t1=8.0), dict(a=4.75, w=0.065, t0=2.4, t1=9.2, wob=0.10),
               dict(band=True, a=0.75, arc=0.55, t=5.5, thick=1.4), dict(band=True, a=3.95, arc=0.5, t=4.8, thick=1.3)],
    ),
    "island_a": dict(
        target=(180.0, 120.0), hp0=12.0, cliff_amp=2.4, plateau=(8.3, 15.7), max_h=28.0,
        coast_amp=(0.11, 0.07, 0.05, 0.03), coast_ph=(1.1, 2.6, 0.4, 4.9), coast_low=(0.07, 2.4),
        coast_rot=-0.25, seed=521, ntheta=88, crag_rise=5.6,
        peaks=[dict(u=-0.30, v=-0.46, A=1.0, ru=0.38, rv=0.34, rot=0.5),
               dict(u=0.46, v=0.30, A=0.60, ru=0.34, rv=0.30, rot=-0.6),
               dict(u=-0.05, v=0.55, A=0.42, ru=0.28, rv=0.26, rot=0.2)],
        crags=[
            dict(u=-0.30, v=-0.46, top=28.0, R=5.4, m=6, q=1, lean=(-0.5, -0.4), k=4),
            dict(u=-0.30, v=-0.46, ox=6.0, oz=3.4, top=25.6, R=4.2, m=5, q=2, lean=(0.5, 0.3), k=3),
            dict(u=-0.30, v=-0.46, ox=-5.4, oz=2.0, top=23.2, R=3.8, m=7, q=1, lean=(-0.5, 0.3), k=3),
            dict(u=-0.30, v=-0.46, ox=1.4, oz=-5.0, top=21.6, R=3.2, m=5, q=3, lean=(0.2, -0.5), k=3),
            dict(u=0.46, v=0.30, top=25.0, R=4.6, m=6, q=2, lean=(0.5, 0.4), k=3),
            dict(u=0.46, v=0.30, ox=-4.0, oz=3.2, top=21.2, R=3.2, m=5, q=1, lean=(-0.3, 0.4), k=3),
        ],
        buttresses=[
            dict(a=-1.05, rel=0.96, top=18.0, R=4.4, m=5, q=2, lean=(0.3, 0.3), k=3),
            dict(a=0.25, rel=0.95, top=16.5, R=4.0, m=6, q=1, lean=(-0.3, 0.2), k=3),
            dict(a=1.55, rel=0.96, top=19.2, R=4.8, m=6, q=3, lean=(0.2, 0.5), k=3),
            dict(a=2.85, rel=0.95, top=17.0, R=4.2, m=5, q=1, lean=(0.4, -0.2), k=3),
            dict(a=4.05, rel=0.96, top=19.5, R=4.6, m=7, q=2, lean=(-0.3, -0.4), k=3),
            dict(a=5.25, rel=0.95, top=16.0, R=3.8, m=5, q=3, lean=(-0.4, 0.2), k=3),
        ],
        veins=[dict(a=0.25, w=0.07, t0=1.8, t1=8.8), dict(a=2.85, w=0.075, t0=2.2, t1=9.0, wob=0.12),
               dict(a=4.05, w=0.07, t0=1.6, t1=8.6), dict(a=5.25, w=0.065, t0=2.4, t1=9.2, wob=0.10),
               dict(band=True, a=1.55, arc=0.55, t=5.8, thick=1.4), dict(band=True, a=4.55, arc=0.5, t=5.0, thick=1.3)],
    ),
    "island_b": dict(
        target=(130.0, 90.0), hp0=9.0, cliff_amp=1.8, plateau=(6.2, 11.8), max_h=20.0,
        coast_amp=(0.10, 0.07, 0.045, 0.03), coast_ph=(2.2, 0.7, 4.0, 1.5), coast_low=(0.06, 0.6),
        coast_rot=0.8, seed=541, ntheta=84, crag_rise=4.6,
        peaks=[dict(u=0.28, v=0.40, A=1.0, ru=0.40, rv=0.36, rot=-0.5),
               dict(u=-0.42, v=-0.28, A=0.55, ru=0.32, rv=0.30, rot=0.4)],
        crags=[
            dict(u=0.28, v=0.40, top=20.0, R=4.2, m=6, q=1, lean=(0.4, 0.4), k=4),
            dict(u=0.28, v=0.40, ox=-4.4, oz=2.4, top=18.0, R=3.3, m=5, q=2, lean=(-0.4, 0.2), k=3),
            dict(u=0.28, v=0.40, ox=1.8, oz=-3.6, top=16.6, R=2.9, m=5, q=3, lean=(0.2, -0.4), k=3),
            dict(u=-0.42, v=-0.28, top=16.2, R=3.4, m=6, q=2, lean=(-0.3, -0.3), k=3),
        ],
        buttresses=[
            dict(a=-1.35, rel=0.96, top=13.8, R=3.6, m=5, q=1, lean=(0.3, 0.2), k=3),
            dict(a=-0.25, rel=0.95, top=12.6, R=3.4, m=6, q=2, lean=(-0.2, 0.3), k=3),
            dict(a=0.95, rel=0.96, top=15.0, R=4.0, m=6, q=3, lean=(0.3, 0.4), k=3),
            dict(a=2.25, rel=0.95, top=13.2, R=3.6, m=5, q=2, lean=(-0.3, 0.2), k=3),
            dict(a=3.65, rel=0.96, top=14.4, R=3.8, m=7, q=1, lean=(0.2, -0.3), k=3),
            dict(a=4.85, rel=0.95, top=12.8, R=3.4, m=5, q=3, lean=(-0.3, -0.2), k=3),
        ],
        veins=[dict(a=-0.25, w=0.08, t0=1.4, t1=6.6), dict(a=0.95, w=0.075, t0=1.6, t1=6.8, wob=0.10),
               dict(a=3.65, w=0.075, t0=1.5, t1=6.4),
               dict(band=True, a=2.25, arc=0.55, t=4.0, thick=1.2), dict(band=True, a=5.3, arc=0.5, t=3.6, thick=1.2)],
    ),
    "island_c": dict(
        target=(200.0, 140.0), hp0=18.5, cliff_amp=3.6, plateau=(12.2, 24.6), max_h=42.0,
        coast_amp=(0.09, 0.06, 0.04, 0.025), coast_ph=(0.9, 2.4, 4.2, 5.4), coast_low=(0.08, 3.0),
        coast_rot=0.15, seed=561, ntheta=90, crag_rise=6.8,
        peaks=[dict(u=-0.32, v=-0.22, A=1.0, ru=0.40, rv=0.36, rot=0.35),
               dict(u=0.34, v=0.24, A=0.78, ru=0.38, rv=0.34, rot=-0.5),
               dict(u=0.02, v=-0.52, A=0.55, ru=0.32, rv=0.30, rot=0.1)],
        crags=[
            dict(u=-0.32, v=-0.22, top=42.0, R=6.2, m=6, q=1, lean=(-0.6, 0.2), k=4),
            dict(u=-0.32, v=-0.22, ox=7.0, oz=4.0, top=38.4, R=5.0, m=5, q=2, lean=(0.6, 0.4), k=3),
            dict(u=-0.32, v=-0.22, ox=-6.2, oz=3.0, top=35.6, R=4.4, m=7, q=1, lean=(-0.5, 0.4), k=3),
            dict(u=-0.32, v=-0.22, ox=2.0, oz=-6.0, top=37.0, R=4.2, m=5, q=3, lean=(0.3, -0.6), k=3),
            dict(u=0.34, v=0.24, top=34.4, R=5.0, m=6, q=2, lean=(0.5, 0.3), k=3),
            dict(u=0.34, v=0.24, ox=-5.0, oz=3.4, top=30.8, R=3.8, m=5, q=1, lean=(-0.4, 0.4), k=3),
            dict(u=0.02, v=-0.52, top=32.0, R=4.6, m=6, q=3, lean=(0.2, -0.5), k=3),
            dict(u=0.02, v=-0.52, ox=4.6, oz=1.4, top=28.4, R=3.4, m=5, q=2, lean=(0.4, 0.1), k=3),
        ],
        buttresses=[
            dict(a=-1.2, rel=0.96, top=27.5, R=5.4, m=6, q=1, lean=(0.4, 0.3), k=3),
            dict(a=-0.15, rel=0.95, top=25.0, R=5.0, m=5, q=2, lean=(-0.4, 0.3), k=3),
            dict(a=0.95, rel=0.96, top=29.0, R=5.8, m=6, q=3, lean=(0.3, 0.6), k=3),
            dict(a=2.1, rel=0.95, top=26.0, R=5.0, m=7, q=1, lean=(0.4, -0.3), k=3),
            dict(a=3.35, rel=0.96, top=30.0, R=5.6, m=6, q=2, lean=(-0.4, -0.4), k=3),
            dict(a=4.55, rel=0.95, top=26.5, R=5.2, m=5, q=3, lean=(-0.5, 0.2), k=3),
            dict(a=5.45, rel=0.96, top=28.4, R=5.0, m=6, q=1, lean=(0.2, -0.5), k=3),
        ],
        veins=[dict(a=-0.15, w=0.065, t0=3.0, t1=14.5), dict(a=0.95, w=0.06, t0=3.6, t1=15.0, wob=0.16),
               dict(a=2.1, w=0.065, t0=3.0, t1=14.0), dict(a=3.35, w=0.06, t0=3.4, t1=14.8, wob=0.14),
               dict(a=4.55, w=0.065, t0=3.2, t1=14.2), dict(a=5.45, w=0.06, t0=3.8, t1=15.2, wob=0.12),
               dict(band=True, a=1.5, arc=0.55, t=8.6, thick=1.8), dict(band=True, a=3.9, arc=0.5, t=7.6, thick=1.7),
               dict(band=True, a=5.9, arc=0.45, t=9.4, thick=1.6)],
    ),
}


def _island_coast_fn(spec):
    amps = spec["coast_amp"]
    phs = spec["coast_ph"]
    low_amp, low_ph = spec["coast_low"]
    rot = spec.get("coast_rot", 0.0)
    seed = spec["seed"]

    def coast(th):
        th2 = th + rot
        c = 1.0 + low_amp * np.sin(2.0 * th2 + low_ph)
        for k, (a, p) in enumerate(zip(amps, phs)):
            c = c + a * np.sin((3 + 2 * k) * th2 + p)
        c = c + 0.055 * np.sin(7.0 * th2 + 0.9 + seed * 0.013) + 0.028 * np.sin(11.0 * th2 + 1.7)
        c = c + 0.055 * (ridged2(np.cos(th2) * 2.6 + 2.0, np.sin(th2) * 2.6, seed + 9, octaves=2) - 0.5)
        c = c + 0.035 * fbm2(np.cos(th2) * 2.2 + 3.0, np.sin(th2) * 2.2, seed + 5, octaves=2)
        return c

    return coast


def _island_fields(spec, ax, az):
    """Liefert fields(x, z) -> (h_ohne_gipfel, gipfel_roh, dc, theta, t)."""
    coast = _island_coast_fn(spec)
    hp0 = spec["hp0"]
    pmin, pmax = spec["plateau"]
    seed = spec["seed"]
    peaks = spec.get("peaks", [])
    pad = spec.get("pad")

    def R_e(th):
        return 1.0 / np.sqrt((np.cos(th) / ax) ** 2 + (np.sin(th) / az) ** 2)

    def fields(x, z):
        x = np.asarray(x, dtype=float)
        z = np.asarray(z, dtype=float)
        th = np.arctan2(z, x)
        r = np.hypot(x, z)
        Re = R_e(th)
        Rc = Re * coast(th)
        dc = r - Rc
        # Unterwasser-Sockel
        h_under = pchip([0.0, 1.5, 4.0, 9.0, 16.0, 26.0, 40.0, 62.0],
                        [0.15, -0.55, -2.3, -6.4, -11.0, -14.6, -16.8, -17.8], dc)
        reef = smoothstep(0.0, 5.0, dc) * (1.0 - 0.6 * smoothstep(22.0, 48.0, dc))
        h_under = h_under + reef * (1.0 * fbm2(x * 0.08, z * 0.08, seed + 11, octaves=3)
                                    + 0.8 * (ridged2(x * 0.07 + 1.5, z * 0.07, seed + 13, octaves=2) - 0.45))
        # Land: Klippe + Plateau
        t = np.maximum(-dc, 0.0)
        Hc = hp0 + spec["cliff_amp"] * (0.6 * np.sin(2.0 * th + 0.7) + 0.4 * np.sin(3.0 * th + 2.5)
                                        + 0.3 * np.sin(5.0 * th + 0.2))
        f = 0.20 * smoothstep(0.0, 1.5, t) + 0.38 * smoothstep(1.0, 3.6, t) + 0.42 * smoothstep(3.0, 7.2, t)
        f = 0.68 * f + 0.32 * (np.floor(f * 3.2 + 0.20) / 3.2)
        f = np.clip(f, 0.0, 1.0)
        cliff_mask = smoothstep(0.5, 2.2, t) * (1.0 - smoothstep(6.6, 10.5, t))
        crag_n = (2.1 * (ridged2(x * 0.10 + 4.0, z * 0.10 + 2.0, seed + 21, octaves=3) - 0.42)
                  + 1.1 * fbm2(x * 0.065, z * 0.065, seed + 23, octaves=2))
        h_rock = Hc * f + cliff_mask * crag_n
        inland_mask = smoothstep(6.0, 10.5, t)
        var = (1.55 * fbm2(x * 0.045 + 2.0, z * 0.045, seed + 31, octaves=3)
               + 0.9 * (ridged2(x * 0.06, z * 0.06 + 4.0, seed + 33, octaves=2) - 0.45))
        inter = Hc + var
        lo, hi = pmin + 0.25, pmax - 0.25
        inter_c = np.where(inter < lo, lo + (inter - lo) * 0.18, np.where(inter > hi, hi + (inter - hi) * 0.18, inter))
        h_land = h_rock + inland_mask * (inter_c - Hc)
        if pad is not None:
            pdist = np.hypot(x - pad["cx"], z - pad["cz"])
            pw = smoothstep(pad["r"] * 1.35, pad["r"] * 0.70, pdist) * smoothstep(2.5, 7.0, t)
            pad_h = pad["h"] + 0.35 * fbm2(x * 0.12, z * 0.12, seed + 41, octaves=2)
            h_land = h_land + (pad_h - h_land) * pw
        # Gipfel
        P = np.zeros_like(x)
        for pk in peaks:
            px = pk["u"] * ax
            pz = pk["v"] * az
            ang = pk.get("rot", 0.0)
            ex = (x - px) * np.cos(ang) + (z - pz) * np.sin(ang)
            ez = -(x - px) * np.sin(ang) + (z - pz) * np.cos(ang)
            rx = pk["ru"] * ax
            rz = pk["rv"] * az
            d = np.sqrt((ex / rx) ** 2 + (ez / rz) ** 2)
            fall = np.clip(1.0 - d, 0.0, 1.0) ** 1.5
            rough = 0.60 + 0.40 * ridged2(x * 0.085 + pk["u"] * 3.0, z * 0.085 + pk["v"] * 3.0, seed + 51, octaves=2)
            P = P + pk["A"] * fall * rough * smoothstep(4.0, 9.0, t)
        h = np.where(dc <= 0.0, h_land, h_under)
        return h, P, dc, th, t

    return fields


def _fit_island_axes(spec):
    """Skaliert ax/az, bis die Landflaeche (y > 0) die Zielausdehnung (X x Z) trifft."""
    tx, tz = spec["target"]
    ax = tx / 2.05
    az = tz / 2.05
    for _ in range(7):
        fields = _island_fields(spec, ax, az)
        gx = np.linspace(-1.9 * ax, 1.9 * ax, 151)
        gz = np.linspace(-1.9 * az, 1.9 * az, 121)
        XX, ZZ = np.meshgrid(gx, gz)
        h, P, dc, th, t = fields(XX, ZZ)
        land = (dc <= 0.0) | (h > 0.25)
        bx = XX[land]
        bz = ZZ[land]
        w = max(bx.max() - bx.min(), 1.0)
        d = max(bz.max() - bz.min(), 1.0)
        ax *= tx / w
        az *= tz / d
    return ax, az


def _island_peak_scale(spec, ax, az, fields):
    """Skaliert das Gipfelfeld so, dass die Heightfield-Oberflaeche max_h - crag_rise erreicht."""
    target_hf = spec["max_h"] - spec["crag_rise"]
    gx = np.linspace(-1.6 * ax, 1.6 * ax, 161)
    gz = np.linspace(-1.6 * az, 1.6 * az, 131)
    XX, ZZ = np.meshgrid(gx, gz)
    h0, P0, dc0, th0, t0 = fields(XX, ZZ)
    lo, hi = 0.0, 120.0
    for _ in range(30):
        mid = 0.5 * (lo + hi)
        if np.max(h0 + mid * P0) < target_hf:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


ISLAND_RINGS = [0.0, 0.10, 0.20, 0.30, 0.40, 0.50, 0.59, 0.67, 0.74, 0.80, 0.84, 0.87, 0.895,
                0.915, 0.932, 0.947, 0.960, 0.972, 0.983, 0.993, 1.002, 1.015, 1.035, 1.065,
                1.10, 1.15, 1.21, 1.28, 1.36, 1.45, 1.55]


def _rock_tower(seed, gx, gz, base_y, top_y, R, lean=(0.0, 0.0), m=5, q=0, k=3, cor=0.2,
                strata=None, veins=None, tag="crag"):
    """Fels-Saeule fuer Insel-Gipfel/Klippenbollwerke (Position in Godot-Koordinaten)."""
    H = top_y - base_y
    fracs = [(-0.18, 0.80), (0.0, 1.00), (0.20, 0.95), (0.42, 0.86), (0.62, 0.74), (0.78, 0.58),
             (0.90, 0.40), (1.0, 0.16)]
    prof = [(base_y + f * H, R * rf) for f, rf in fracs]
    z_bot_t = base_y - 0.18 * H
    lx, lz = lean  # Lean in Godot-Richtung (x, z) -> Blender (x, y=-z)
    # Hohe Klippen-Bollwerke mit schlankerem Gitter (Budget), kurze Gipfelfelsen feiner
    if H > 9.0:
        kk = 2
        nz_t = max(12, int(round(H / 0.95)))
    else:
        kk = min(int(k), 3)
        nz_t = max(12, int(round(H / 0.72)))
    return _col(seed, (gx, -gz), top_y, prof,
                lean=[(0.0, 0.0, 0.0), (0.55, lx * 0.55, -lz * 0.55), (1.0, lx, -lz)],
                z_bot=z_bot_t, nz=nz_t, facet=dict(m=m, q=q, corner_jitter=cor, k=kk),
                strata=strata or dict(layer_h=2.35, amp=0.16, tilt1=1.4, tilt2=0.65, tilt3=0.25,
                                      ph1=0.5 + 0.35 * q, ph2=1.8 + 0.2 * q, ph3=0.7 + 0.4 * q),
                ridges=[_ridge(0.5 + 0.4 * q, 0.26, 0.30, p=0.55, tw=0.35, j=0.05, z0=0.05, z1=1.0, taper=0.1),
                        _ridge(2.6 + 0.3 * q, 0.24, 0.28, p=0.55, tw=0.30, j=0.05, z0=0.0, z1=0.95, taper=0.1),
                        _ridge(1.7 + 0.2 * q, 0.30, 0.16, p=1.1, tw=0.4, j=0.04, z0=0.08, z1=0.94, sign=-1.0)],
                veins=veins or [], apex=dict(dx=0.35 * math.cos(seed * 1.7), dy=0.35 * math.sin(seed * 1.7), dz=0.0))


def build_island(name):
    spec = ISLAND_SPECS[name]
    ax, az = _fit_island_axes(spec)
    fields = _island_fields(spec, ax, az)
    pscale = _island_peak_scale(spec, ax, az, fields)
    coast = _island_coast_fn(spec)
    ntheta = spec["ntheta"]
    S = ISLAND_RINGS
    th = np.linspace(0.0, 2.0 * np.pi, ntheta, endpoint=False)
    Re = 1.0 / np.sqrt((np.cos(th) / ax) ** 2 + (np.sin(th) / az) ** 2)
    Rc = Re * coast(th)
    X = np.zeros((len(S), ntheta))
    Z = np.zeros((len(S), ntheta))
    H = np.zeros((len(S), ntheta))
    DC = np.zeros((len(S), ntheta))
    TT = np.zeros((len(S), ntheta))
    for j, s in enumerate(S):
        r = s * Rc
        X[j] = r * np.cos(th)
        Z[j] = r * np.sin(th)
    h0, P0, dc0, th0, t0 = fields(X, Z)
    H = h0 + pscale * P0
    DC = dc0
    TT = t0
    # Zentrum
    hc, Pc, dcc, thc, tc = fields(np.array([0.0]), np.array([0.0]))
    h_center = float(hc[0] + pscale * Pc[0])

    # --- Quellmaterialien (Adern auf Klippen; sparsam: 3 duenne Kluefte + 1 Seam)
    raw_veins = spec.get("veins", [])
    veins = []
    for v in raw_veins:
        if v.get("band"):
            continue
        if len(veins) < 3:
            vv = dict(v)
            vv["w"] = v.get("w", 0.07) * 0.62
            veins.append(vv)
    for v in raw_veins:
        if v.get("band"):
            vv = dict(v)
            vv["arc"] = v.get("arc", 0.5) * 0.85
            vv["thick"] = v.get("thick", 1.2) * 0.72
            veins.append(vv)
            break
    # Quad-Zentren (mit Umlauf i -> i+1 mod ntheta)
    i2 = (np.arange(ntheta) + 1) % ntheta
    xc = 0.25 * (X[:-1, :] + X[:-1, i2] + X[1:, i2] + X[1:, :])
    zc = 0.25 * (Z[:-1, :] + Z[:-1, i2] + Z[1:, i2] + Z[1:, :])
    dcc = 0.25 * (DC[:-1, :] + DC[:-1, i2] + DC[1:, i2] + DC[1:, :])
    tc = 0.25 * (TT[:-1, :] + TT[:-1, i2] + TT[1:, i2] + TT[1:, :])
    thc = np.arctan2(zc, xc)
    glow = np.zeros(xc.shape, dtype=bool)
    cliff = (dcc <= 0.3) & (tc > 0.6) & (tc < 11.0)
    for v in veins:
        if v.get("band"):
            arc_mask = np.abs(angdiff(thc, v["a"])) < v.get("arc", 0.5)
            glow |= cliff & arc_mask & (np.abs(tc - (v["t"] + 0.7 * np.sin(3.0 * thc + v["a"]))) < v.get("thick", 1.2) * 0.5)
        else:
            a_th = v["a"] + v.get("wob", 0.08) * np.sin(tc * 0.45 + v["a"] * 1.3)
            w = v.get("w", 0.07)
            glow |= cliff & (np.abs(angdiff(thc, a_th)) < w) & (tc > v["t0"]) & (tc < v["t1"])

    mb = MeshBuilder()
    for j in range(len(S)):
        for i in range(ntheta):
            mb.add_vert((X[j, i], -Z[j, i], H[j, i]), (X[j, i] / 12.0, Z[j, i] / 12.0))
    # Zentrum + erster Ring
    ic = mb.add_vert((0.0, 0.0, h_center), (0.0, 0.0))
    idx = np.arange(len(S) * ntheta).reshape(len(S), ntheta)
    for i in range(ntheta):
        i2 = (i + 1) % ntheta
        mb.add_face((ic, int(idx[0, i2]), int(idx[0, i])), "Rock_Strata")
    for j in range(len(S) - 1):
        for i in range(ntheta):
            i2 = (i + 1) % ntheta
            face = (int(idx[j, i]), int(idx[j, i2]), int(idx[j + 1, i2]), int(idx[j + 1, i]))
            mb.add_face(face, "Rock_Glow" if glow[j, i] else "Rock_Strata")

    # --- Gipfel-Felsen (auf den Peaks, erreichen max_h exakt)
    def hf_at(gx_, gz_):
        hh, PP, dd, tt, ttt = fields(np.array([gx_]), np.array([gz_]))
        return float(hh[0] + pscale * PP[0])

    for ci, cr in enumerate(spec.get("crags", [])):
        gx = cr["u"] * ax + cr.get("ox", 0.0)
        gz = cr["v"] * az + cr.get("oz", 0.0)
        hb = hf_at(gx, gz)
        base_y = hb - 2.6
        top = cr["top"]
        if top < hb + 2.0:
            top = hb + 2.0
        vein = None
        if ci % 2 == 0:
            vein = [dict(kind="vertical", a=0.7 + 0.6 * ci, z0=top - (top - base_y) * 0.62, z1=top - 1.2, width=0.55, wob=0.16, wob_f=0.22)]
        mb.merge(_build_pieces([_rock_tower(seed=900 + ci * 7 + int(ax), gx=gx, gz=gz, base_y=base_y, top_y=top,
                                           R=cr["R"], lean=cr.get("lean", (0.0, 0.0)), m=cr["m"], q=cr["q"],
                                           k=cr.get("k", 3), veins=vein)]))
    # --- Klippen-Bollwerke am Ufer
    for bi, bt in enumerate(spec.get("buttresses", [])):
        a = bt["a"]
        Re_b = 1.0 / math.sqrt((math.cos(a) / ax) ** 2 + (math.sin(a) / az) ** 2)
        Rc_b = Re_b * float(coast(np.array([a]))[0])
        r = bt["rel"] * Rc_b
        gx = r * math.cos(a)
        gz = r * math.sin(a)
        top = bt["top"] + 2.2
        vein = None
        if bi % 2 == 0:
            vein = [dict(kind="vertical", a=0.9 + 0.5 * bi, z0=-2.0, z1=top - 2.0, width=0.6, wob=0.18, wob_f=0.2)]
        mb.merge(_build_pieces([_rock_tower(seed=1200 + bi * 11 + spec["seed"], gx=gx, gz=gz, base_y=-4.2,
                                           top_y=top, R=bt["R"] * 0.86, lean=bt.get("lean", (0.0, 0.0)),
                                           m=bt["m"], q=bt["q"], k=bt.get("k", 3), veins=vein)]))
    return mb


def build_island_collision(name):
    """Low-poly Kollision (Rechteckgitter ueber die Insel, gleiche Hoehenfunktion)."""
    spec = ISLAND_SPECS[name]
    ax, az = _fit_island_axes(spec)
    fields = _island_fields(spec, ax, az)
    pscale = _island_peak_scale(spec, ax, az, fields)
    half_x = 1.58 * ax
    half_z = 1.58 * az
    step = 7.5
    nx = max(8, int(round(2.0 * half_x / step)))
    nz = max(6, int(round(2.0 * half_z / step)))
    xs = np.linspace(-half_x, half_x, nx + 1)
    zs = np.linspace(-half_z, half_z, nz + 1)

    def hfunc(x, z):
        hh, PP, dd, tt, ttt = fields(x, z)
        return hh + pscale * PP

    mb, Y, X, Z = _build_grid_surface(xs, zs, hfunc, None, "Rock_Strata", uv_scale=12.0)
    return mb


# ============================================================================
# 8. Sunken Rib (gigantischer versunkener Rippenbogen, Ursprung Bodenmitte)
# ============================================================================

def _rib_bone(A, H, y0, y_crown, r_foot, r_crown, seed, nth=24, nz=44, joints=6,
              depth_scale=1.10, asym=0.0, veins=None):
    """Ein Rippenbogen-Knochen als geschlossener Loft (Blender: X Spannweite, Y Tiefe, Z hoch)."""
    t = np.linspace(0.0, 1.0, nz)
    phi = np.pi * t
    cx = -A * np.cos(phi) + asym * np.sin(2.0 * phi)
    # Gesamthoehe H inkl. Querschnittsradius am Scheitel
    cz = -2.5 + (H - 2.55 + 2.5) * np.sin(phi) ** 0.92
    cy = y0 + (y_crown - y0) * np.sin(phi) ** 1.35
    C = np.stack([cx, cy, cz], axis=-1)
    dC = np.gradient(C, t, axis=0)
    Tn = dC / np.maximum(np.linalg.norm(dC, axis=1, keepdims=True), 1e-9)
    Yhat = np.array([0.0, 1.0, 0.0])
    U = np.cross(Yhat[None, :], Tn)
    U /= np.maximum(np.linalg.norm(U, axis=1, keepdims=True), 1e-9)
    V = np.cross(Tn, U)
    base_r = r_crown + (r_foot - r_crown) * (1.0 - np.sin(phi) ** 0.7)
    u = t * joints + 0.5
    g = np.abs((u % 1.0) - 0.5) * 2.0
    bulge = 1.0 + 0.17 * np.exp(-(g / 0.26) ** 2) - 0.05 * np.exp(-((g - 1.0) / 0.22) ** 2)
    end_w = 1.0 + 0.20 * np.exp(-((t - 0.0) / 0.055) ** 2) + 0.20 * np.exp(-((t - 1.0) / 0.055) ** 2)
    r = base_r * bulge * end_w
    th = np.linspace(0.0, 2.0 * np.pi, nth, endpoint=False)[None, :]
    dth = 2.0 * np.pi / nth
    tt = t[:, None]
    A_ang = np.ones((nz, nth)) + 0.075 * fbm3(np.cos(th) * 1.3 + 2.0, np.sin(th) * 1.3, tt * 4.0, seed + 5, octaves=2)
    for k, (a0, hh, w, p, tw) in enumerate([(0.35, 0.14, 0.44, 0.65, 0.30), (1.75, 0.13, 0.40, 0.60, 0.20),
                                            (3.15, 0.15, 0.46, 0.62, -0.25), (4.55, 0.12, 0.42, 0.60, 0.25),
                                            (5.55, 0.11, 0.38, 0.65, -0.20)]):
        aa = a0 + tw * tt + 0.10 * np.sin(tt * 5.0 + k * 1.3)
        A_ang = A_ang + hh * np.clip(1.0 - np.abs(angdiff(th, aa)) / w, 0.0, 1.0) ** p
    for k, (a0, hh, w, tw) in enumerate([(1.05, 0.10, 0.23, 0.35), (2.45, 0.11, 0.25, 0.25),
                                         (3.85, 0.10, 0.23, -0.30), (5.00, 0.09, 0.21, 0.20)]):
        aa = a0 + tw * tt + 0.08 * np.sin(tt * 4.0 + k)
        A_ang = A_ang - hh * np.clip(1.0 - np.abs(angdiff(th, aa)) / w, 0.0, 1.0) ** 1.15
    ax = r[:, None] * A_ang
    ay = r[:, None] * depth_scale * A_ang
    P = C[:, None, :] + U[:, None, :] * (ax * np.cos(th))[:, :, None] + V[:, None, :] * (ay * np.sin(th))[:, :, None]
    # Glutadern (laengs + Gelenkbaender)
    glow = np.zeros((nz - 1, nth), dtype=bool)
    zc = 0.5 * (t[:-1] + t[1:])[:, None]
    thc = ((np.arange(nth) + 0.5) * dth)[None, :]
    dt_row = 1.0 / (nz - 1)
    for v in (veins or []):
        if v.get("kind", "v") == "v":
            ang = v["a"] + v.get("tw", 0.0) * zc
            d = np.maximum(0.0, np.abs(angdiff(thc, ang)) - 0.5 * dth)
            glow |= (d < v.get("w", 0.13)) & (zc > v.get("t0", 0.05)) & (zc < v.get("t1", 0.95))
        else:
            glow |= (np.abs(zc - v["t"]) < 0.62 * dt_row) & (np.abs(angdiff(thc, v["a"])) < v.get("arc", 0.55))
    mb = MeshBuilder()
    # Bogenlaenge fuer UVs
    seg = np.linalg.norm(np.diff(C, axis=0), axis=1)
    s_len = np.concatenate([[0.0], np.cumsum(seg)])
    uv_scale = 8.0
    circ = 2.0 * np.pi * float(np.mean(base_r))
    for i in range(nz):
        for j in range(nth):
            mb.add_vert(P[i, j], (j / nth * (circ / uv_scale), s_len[i] / uv_scale))
    idx = np.arange(nz * nth).reshape(nz, nth)
    for i in range(nz - 1):
        for j in range(nth):
            j2 = (j + 1) % nth
            mb.add_face((int(idx[i, j]), int(idx[i, j2]), int(idx[i + 1, j2]), int(idx[i + 1, j])),
                        "Rock_Glow" if glow[i, j] else "Rock_Strata")
    # Endkappen (Fussenden, unter dem Boden eingebettet)
    c0 = C[0] - Tn[0] * 0.7
    i0 = mb.add_vert(c0, (0.5, 0.0))
    for j in range(nth):
        j2 = (j + 1) % nth
        mb.add_face((i0, int(idx[0, j2]), int(idx[0, j])), "Rock_Strata")
    c1 = C[-1] + Tn[-1] * 0.7
    i1 = mb.add_vert(c1, (0.5, s_len[-1] / uv_scale))
    for j in range(nth):
        j2 = (j + 1) % nth
        mb.add_face((i1, int(idx[-1, j]), int(idx[-1, j2])), "Rock_Strata")
    return mb


def build_sunken_rib():
    """Rippenbogen: Spannweite ~55 m (Fussmitten), Hoehe 40 m, Tiefe ~21 m. Ursprung Bodenmitte."""
    mb = MeshBuilder()
    # Hauptrippe
    mb.merge(_rib_bone(24.5, 40.0, 0.0, 0.0, 2.95, 2.35, 701, nth=28, nz=52, joints=7, depth_scale=1.10, asym=0.8,
                       veins=[dict(kind="v", a=0.60, tw=0.25, t0=0.08, t1=0.44, w=0.14),
                              dict(kind="v", a=0.72, tw=0.25, t0=0.56, t1=0.90, w=0.14),
                              dict(kind="v", a=3.45, tw=-0.2, t0=0.12, t1=0.46, w=0.13),
                              dict(kind="v", a=4.70, tw=0.3, t0=0.58, t1=0.93, w=0.12),
                              dict(kind="b", t=0.42, a=1.20, arc=0.62),
                              dict(kind="b", t=0.64, a=3.10, arc=0.55)]))
    # Innenrippen (seitlich, legen sich nach oben auseinander)
    for sgn, sd in ((-1.0, 711), (1.0, 712)):
        mb.merge(_rib_bone(23.6, 36.2, 4.1 * sgn, 5.2 * sgn, 2.55, 1.95, sd, nth=22, nz=42, joints=6,
                           depth_scale=1.08, asym=0.6,
                           veins=[dict(kind="v", a=0.85, tw=0.2, t0=0.10, t1=0.42, w=0.15),
                                  dict(kind="v", a=3.90, tw=-0.2, t0=0.56, t1=0.90, w=0.14),
                                  dict(kind="b", t=0.60, a=1.8, arc=0.5)]))
    # Aussenrippen
    for sgn, sd in ((-1.0, 721), (1.0, 722)):
        mb.merge(_rib_bone(21.2, 30.5, 8.0 * sgn, 9.4 * sgn, 2.05, 1.60, sd, nth=18, nz=32, joints=5,
                           depth_scale=1.04, asym=0.4,
                           veins=[dict(kind="v", a=2.25, tw=0.2, t0=0.14, t1=0.46, w=0.17),
                                  dict(kind="b", t=0.56, a=4.4, arc=0.55)]))
    # Felsbrocken an den Fuessen (versunken, verwachsen)
    feet = [
        (24.8, 0.6, 8.4, 3.8, 6, 1), (21.4, 3.6, 5.8, 2.9, 5, 2), (21.6, -3.4, 6.4, 3.0, 6, 3),
        (-24.6, -0.8, 9.0, 4.0, 5, 1), (-21.2, 3.7, 6.0, 3.0, 6, 2), (-21.4, -3.8, 6.8, 3.1, 5, 3),
        (23.4, 7.4, 4.6, 2.4, 5, 2), (-23.4, 7.2, 4.8, 2.4, 6, 1),
        (23.2, -7.2, 4.9, 2.5, 5, 3), (-23.6, -7.0, 4.5, 2.4, 5, 2),
    ]
    for k, (bx, by, top, R, m, q) in enumerate(feet):
        mb.merge(_build_pieces([_rock_tower(seed=1500 + k * 13, gx=bx, gz=by, base_y=-3.4, top_y=top, R=R,
                                           lean=(0.35 * math.cos(k * 1.3), 0.35 * math.sin(k * 1.3)),
                                           m=m, q=q, k=2,
                                           veins=[dict(kind="band", z=top * 0.55, a=1.0 + 0.4 * k, arc=0.55, thick=0.5, wob=0.5, ph=0.4)] if k % 3 == 0 else None)]))
    return mb


# ============================================================================
# 9. Flora (Ursprung Basis, +Z in Blender = +Y in Godot; fuer MultiMesh)
# ============================================================================

def _bez(p0, p1, p2, t):
    """Quadratische Bezier-Kurve (vektorisiert)."""
    t = np.asarray(t, dtype=float)[..., None]
    return (1 - t) ** 2 * p0 + 2 * (1 - t) * t * p1 + t ** 2 * p2


def _add_tube(mb, pts, radii, nth, flatten, thick_axis, mat_body, mat_tip=None, tip_frac=0.22,
              cap_base=True, seed=0, uv_scale=1.0, twist=0.0, emit_rim=False):
    """Rohr entlang einer Punktfolge pts (n,3), Radien radii (n,), kreisfoermiger Querschnitt."""
    pts = np.asarray(pts, dtype=float)
    radii = np.asarray(radii, dtype=float)
    n = len(pts)
    tang = np.gradient(pts, axis=0)
    tang /= np.maximum(np.linalg.norm(tang, axis=1, keepdims=True), 1e-9)
    th = np.linspace(0.0, 2.0 * np.pi, nth, endpoint=False)[None, :]
    rings = []
    for i in range(n):
        T = tang[i]
        ref = np.asarray(thick_axis, dtype=float)
        U = ref - T * np.dot(ref, T)
        nu = np.linalg.norm(U)
        if nu < 1e-5:
            U = np.cross(T, np.array([1.0, 0.0, 0.0]))
            nu = np.linalg.norm(U)
        U = U / max(nu, 1e-9)
        V = np.cross(T, U)
        ang = th + twist * (i / max(n - 1, 1))
        cu = (radii[i] * flatten * np.cos(ang))[0]
        cv = (radii[i] * np.sin(ang))[0]
        P = pts[i][None, :] + U[None, :] * cu[:, None] + V[None, :] * cv[:, None]
        rings.append(P)
    rings = np.stack(rings, axis=0)  # (n, nth, 3)
    idx = np.zeros((n, nth), dtype=int)
    for i in range(n):
        for j in range(nth):
            idx[i, j] = mb.add_vert(rings[i, j], (j / nth * 2.0 * np.pi * float(np.mean(radii)) / uv_scale, float(i) / (n - 1)))
    for i in range(n - 1):
        tip_mat = (mat_tip is not None) and (i >= (n - 1) * (1.0 - tip_frac))
        m = mat_tip if tip_mat else mat_body
        for j in range(nth):
            j2 = (j + 1) % nth
            mb.add_face((int(idx[i, j]), int(idx[i, j2]), int(idx[i + 1, j2]), int(idx[i + 1, j])), m)
    # Spitze
    tip_c = pts[-1] + tang[-1] * (radii[-1] * 0.9)
    it = mb.add_vert(tip_c, (0.5, 1.0))
    for j in range(nth):
        j2 = (j + 1) % nth
        mb.add_face((int(idx[-1, j]), int(idx[-1, j2]), it), mat_tip if mat_tip is not None else mat_body)
    if cap_base:
        ib = mb.add_vert(pts[0] - tang[0] * (radii[0] * 0.4), (0.5, 0.0))
        for j in range(nth):
            j2 = (j + 1) % nth
            mb.add_face((ib, int(idx[0, j2]), int(idx[0, j])), mat_body)
    return idx


def _add_coral_tube(mb, base, direction, length, R, seed, nth=10, nz=7, bend=(0.0, 0.0, 0.0),
                    body="Coral_Body", emit="Coral_Emit", rim_t=0.16, inner_depth=0.55, flare=1.12,
                    mat_inner=None):
    """Ein Korallenschwamm-Rohr mit leuchtendem Rand und dunklem Inneren."""
    base = np.asarray(base, dtype=float)
    d = np.asarray(direction, dtype=float)
    d /= np.linalg.norm(d)
    bend = np.asarray(bend, dtype=float)
    t = np.linspace(0.0, 1.0, nz)
    pts = base[None, :] + d[None, :] * (length * t)[:, None] + bend[None, :] * (t ** 2)[:, None]
    # Radius: Fuss breiter, leichte Taille, oben leicht ausladend
    rr = R * (0.78 + 0.30 * t - 0.08 * np.sin(np.pi * t)) * (1.0 + (flare - 1.0) * smoothstep(0.80, 1.0, t))
    tang = np.gradient(pts, t, axis=0)
    tang /= np.maximum(np.linalg.norm(tang, axis=1, keepdims=True), 1e-9)
    Ttop = tang[-1]
    ref = np.array([1.0, 0.0, 0.0])
    if abs(np.dot(ref, Ttop)) > 0.9:
        ref = np.array([0.0, 1.0, 0.0])
    U = ref - Ttop * np.dot(ref, Ttop)
    U /= np.linalg.norm(U)
    V = np.cross(Ttop, U)
    th = np.linspace(0.0, 2.0 * np.pi, nth, endpoint=False)
    # Aussenwand
    rings = []
    for i in range(nz):
        Ti = tang[i]
        Ui = ref - Ti * np.dot(ref, Ti)
        Ui /= np.linalg.norm(Ui)
        Vi = np.cross(Ti, Ui)
        rings.append(pts[i][None, :] + Ui[None, :] * (rr[i] * np.cos(th))[:, None] + Vi[None, :] * (rr[i] * np.sin(th))[:, None])
    rings = np.stack(rings, axis=0)
    # Innenwand + Boden (im Rohr)
    Rtop_o = rr[-1]
    Rtop_i = 0.70 * Rtop_o
    p_rim_in = pts[-1] - Ttop * (0.02 * length)
    p_in1 = pts[-1] - Ttop * (inner_depth * Rtop_o)
    p_in2 = pts[-1] - Ttop * (inner_depth * Rtop_o * 1.9)
    ring_in = [
        p_rim_in[None, :] + U[None, :] * (Rtop_i * np.cos(th))[:, None] + V[None, :] * (Rtop_i * np.sin(th))[:, None],
        p_in1[None, :] + U[None, :] * (0.55 * Rtop_i * np.cos(th))[:, None] + V[None, :] * (0.55 * Rtop_i * np.sin(th))[:, None],
        p_in2[None, :] + U[None, :] * (0.22 * Rtop_i * np.cos(th))[:, None] + V[None, :] * (0.22 * Rtop_i * np.sin(th))[:, None],
    ]
    inner_floor = p_in2 - Ttop * (0.25 * Rtop_o)
    # Vertices anlegen
    def ring_idx(P):
        out = np.zeros((P.shape[0], nth), dtype=int)
        for j in range(nth):
            out[0, j] = mb.add_vert(P[j], (j / nth, 0.0))
        return out[0]
    idx_out = np.zeros((nz, nth), dtype=int)
    for i in range(nz):
        for j in range(nth):
            idx_out[i, j] = mb.add_vert(rings[i, j], (j / nth, float(i) / (nz - 1)))
    idx_rim = [np.array([mb.add_vert(P[j], (j / nth, 1.0)) for j in range(nth)]) for P in ring_in]
    fi = mb.add_vert(inner_floor, (0.5, 1.0))
    # Aussenwand (Coral_Body)
    for i in range(nz - 1):
        for j in range(nth):
            j2 = (j + 1) % nth
            mb.add_face((int(idx_out[i, j]), int(idx_out[i, j2]), int(idx_out[i + 1, j2]), int(idx_out[i + 1, j])), body)
    # Leuchtender Rand: oberer Ring -> Innenlippe
    for j in range(nth):
        j2 = (j + 1) % nth
        mb.add_face((int(idx_out[-1, j]), int(idx_out[-1, j2]), int(idx_rim[0][j2]), int(idx_rim[0][j])), emit)
    # Innenwand (innen sichtbar -> umgekehrte Wicklung)
    inner_mats = [emit, mat_inner or body]
    for k in range(2):
        a, b = idx_rim[k], idx_rim[k + 1]
        for j in range(nth):
            j2 = (j + 1) % nth
            mb.add_face((int(a[j]), int(b[j]), int(b[j2]), int(a[j2])), inner_mats[k])
    for j in range(nth):
        j2 = (j + 1) % nth
        mb.add_face((int(idx_rim[2][j]), int(fi), int(idx_rim[2][j2])), mat_inner or body)
    # Bodenkappe aussen (am Fuss)
    cb = mb.add_vert(pts[0] - tang[0] * (0.3 * R), (0.5, 0.0))
    for j in range(nth):
        j2 = (j + 1) % nth
        mb.add_face((cb, int(idx_out[0, j2]), int(idx_out[0, j])), body)


def _fan_holdfast(mb, r, height, seed, mat="Coral_Body", nth=8):
    """Kleiner Wurzelfuss fuer Korallen."""
    _add_tube(mb, np.array([[0.0, 0.0, -0.08 * height], [0.0, 0.0, 0.25 * height], [0.0, 0.0, 0.5 * height]]),
              np.array([r * 0.95, r * 0.80, r * 0.42]), nth, 1.0, (0.0, 1.0, 0.0), mat, None, 0.0, seed=seed)


def build_coral_fan(height, width, seed, levels=3, branches=2, trunk_r=0.10, emit_tips=True, nth=5):
    """Fächerkoralle: dichotome Verzweigung in einer leicht gekruemmten Fächer-Ebene (XZ)."""
    mb = MeshBuilder()
    rng = np.random.RandomState(seed)
    tips = []

    def grow(base, ang, length, radius, depth, curl):
        # Bogen: Startpunkt, Endpunkt mit leichter Kruemmung in XZ + Y
        ex = base[0] + length * math.sin(ang)
        ez = base[1] + length * math.cos(ang)
        mx = base[0] + 0.5 * length * math.sin(ang * 0.65)
        mz = base[1] + 0.5 * length * math.cos(ang * 0.65)
        ey = base[2] + curl
        p0 = np.array([base[0], base[2], base[1]])      # Blender: (x, y, z)
        p1 = np.array([mx, 0.5 * curl, mz])
        p2 = np.array([ex, ey, ez])
        nseg = 4 if depth <= 1 else 3
        ts = np.linspace(0.0, 1.0, nseg + 1)
        pts = _bez(p0, p1, p2, ts)
        r_end = max(radius * 0.62, 0.012)
        radii = np.linspace(radius, r_end, nseg + 1)
        is_tip = depth >= levels
        _add_tube(mb, pts, radii, nth, 0.62, (0.0, 1.0, 0.0), "Coral_Body",
                  "Coral_Emit" if (is_tip and emit_tips) else None, tip_frac=0.55, cap_base=False,
                  seed=seed, twist=0.5, uv_scale=1.0)
        if is_tip:
            tips.append((ex, ey, ez))
            return
        n_child = branches
        spread = 0.38 + 0.16 * rng.rand()
        for k in range(n_child):
            frac = (k - (n_child - 1) / 2.0) / max(1.0, (n_child - 1) / 2.0) if n_child > 1 else 0.0
            cang = ang + frac * spread + 0.10 * (rng.rand() - 0.5)
            # aeussere Aeste etwas flacher, um einen Fächer zu formen
            cang = cang * 0.92 + 0.05 * math.sin(depth * 1.7 + k)
            clen = length * (0.74 + 0.10 * rng.rand())
            crad = radius * (0.66 + 0.06 * rng.rand())
            grow((ex, ez, ey), cang, clen, crad, depth + 1, curl * 0.6 + 0.04 * (rng.rand() - 0.5))

    # Hauptstamm
    grow((0.0, 0.0, 0.0), 0.0, height * 0.36, trunk_r, 0, 0.0)
    _fan_holdfast(mb, trunk_r * 2.3, height, seed, "Coral_Body")
    # Breite/Height-Feinschliff: Skalierung, damit Zielmasse exakt getroffen werden
    v = np.array(mb.verts)
    xspan = max(v[:, 0].max() - v[:, 0].min(), 1e-6)
    zmax = max(v[:, 2].max(), 1e-6)
    sx = width / xspan
    sz = height / zmax
    cx = 0.5 * (v[:, 0].max() + v[:, 0].min())
    mb.verts = [((p[0] - cx) * sx, p[1] * (0.6 + 0.4 * sx), p[2] * sz) for p in mb.verts]
    return mb


def build_coral_tube_cluster(height, n_tubes, seed, tube_r=0.16, spread=0.55, nth=10, nz=7):
    """Roehrenkoralle: Cluster aus Schwammroehren mit leuchtenden Maendern."""
    mb = MeshBuilder()
    rng = np.random.RandomState(seed)
    R0 = tube_r * height
    _add_tube(mb, np.array([[0.0, 0.0, -0.10 * height], [0.0, 0.0, 0.06 * height], [0.0, 0.0, 0.16 * height]]),
              np.array([R0 * 2.6, R0 * 2.2, R0 * 1.5]), 12, 1.0, (0.0, 1.0, 0.0), "Coral_Body", None, 0.0, seed=seed)
    placed = []
    for i in range(n_tubes):
        for attempt in range(40):
            ang = 2.0 * math.pi * (i / n_tubes) + 0.7 * rng.rand()
            rad = spread * height * (0.22 + 0.55 * rng.rand()) if i > 0 else 0.0
            bx = rad * math.cos(ang)
            bz = rad * math.sin(ang)
            ok = True
            for (px, pz, pr) in placed:
                if math.hypot(bx - px, bz - pz) < 1.9 * pr and i > 0:
                    ok = False
                    break
            if ok:
                placed.append((bx, bz, R0))
                break
        # Hoehe: erste Roehre = voll, weitere 0.55..0.95
        hh = height * (1.0 if i == 0 else 0.56 + 0.36 * rng.rand())
        rr = R0 * (1.0 if i == 0 else 0.72 + 0.24 * rng.rand())
        out = np.array([bx, bz, 0.0])
        nrm = np.linalg.norm(out)
        d = np.array([0.28 * bx / max(rad, 1e-6) + 0.12 * (rng.rand() - 0.5), 0.28 * bz / max(rad, 1e-6) + 0.12 * (rng.rand() - 0.5), 1.0]) if rad > 1e-6 else np.array([0.10 * (rng.rand() - 0.5), 0.10 * (rng.rand() - 0.5), 1.0])
        d /= np.linalg.norm(d)
        bend = np.array([0.18 * bx / max(rad, 1e-6) * hh * 0.6, 0.18 * bz / max(rad, 1e-6) * hh * 0.6, 0.0])
        _add_coral_tube(mb, np.array([bx, bz, -0.06 * height]), d, hh + 0.06 * height, rr, seed + i * 7, nth=nth, nz=nz,
                        bend=bend, rim_t=0.16, inner_depth=0.62, flare=1.10 + 0.10 * rng.rand())
    return mb


def build_coral_rock(height, seed, R=None, n_tufts=9, tuft_scale=1.0, second_dome=False):
    """Korallenbewachsener Fels (Bommie): facettierter Felsdom + Korallentriebe."""
    mb = MeshBuilder()
    R = R or 0.52 * height
    prof = [(0.0, 0.74 * R), (0.16 * height, 0.96 * R), (0.40 * height, 1.0 * R),
            (0.60 * height, 0.88 * R), (0.78 * height, 0.66 * R), (0.92 * height, 0.36 * R), (1.0 * height, 0.12 * R)]
    dome = _col(seed, (0.0, 0.0), height, prof, z_bot=0.0, nz=12,
                facet=dict(m=7, q=seed % 5, corner_jitter=0.22, k=2),
                strata=dict(layer_h=0.34 * height, amp=0.18, tilt1=0.10 * height, tilt2=0.05 * height, tilt3=0.02 * height, ph1=0.4, ph2=1.6, ph3=2.2),
                ridges=[_ridge(0.5 + 0.3 * (seed % 4), 0.22, 0.55, p=0.6, tw=0.4, j=0.05, z0=0.05, z1=1.0),
                        _ridge(2.6, 0.20, 0.50, p=0.6, tw=0.3, j=0.05, z0=0.0, z1=0.95),
                        _ridge(1.6, 0.26, 0.35, p=1.1, tw=0.4, j=0.04, z0=0.08, z1=0.95, sign=-1.0)],
                noise=dict(amp=0.07, crag=0.055, ang_amp=0.10),
                veins=[dict(kind="band", z=height * 0.46, a=1.1 + 0.5 * (seed % 3), arc=0.7, thick=0.42 * height * 0.08, wob=0.12 * height, ph=0.5)])
    mb.merge(_build_pieces([dome]))
    if second_dome:
        prof2 = [(0.0, 0.60 * R * 0.72), (0.18 * height * 0.7, 0.95 * R * 0.72), (0.42 * height * 0.7, 1.0 * R * 0.72),
                 (0.70 * height * 0.7, 0.72 * R * 0.72), (0.90 * height * 0.7, 0.36 * R * 0.72), (height * 0.7, 0.12 * R * 0.72)]
        d2 = _col(seed + 9, (R * 0.80, R * 0.52), height * 0.7, prof2, z_bot=0.0, nz=9,
                  facet=dict(m=6, q=(seed + 2) % 4, corner_jitter=0.24, k=2),
                  strata=dict(layer_h=0.30 * height, amp=0.20, tilt1=0.09 * height, tilt2=0.05 * height, tilt3=0.02 * height, ph1=1.3, ph2=0.5, ph3=2.8),
                  ridges=[_ridge(2.1, 0.22, 0.55, p=0.6, tw=0.35, j=0.05, z0=0.05, z1=1.0),
                          _ridge(4.2, 0.18, 0.5, p=0.6, tw=0.3, j=0.05, z0=0.0, z1=0.95)],
                  noise=dict(amp=0.08, crag=0.06, ang_amp=0.10),
                  apex=dict(dx=0.05 * R, dy=0.04 * R, dz=0.0))
        mb.merge(_build_pieces([d2]))
    # Korallentriebe auf dem Dom verteilen
    rng = np.random.RandomState(seed + 31)
    for k in range(n_tufts):
        ang = 2.0 * math.pi * (k / n_tufts) + 0.6 * rng.rand()
        zfrac = 0.26 + 0.46 * rng.rand()
        # Radius des Doms an dieser Hoehe (Naeherung)
        zz = zfrac * height
        rr = R * float(np.interp(zz, [p[0] for p in prof], [p[1] for p in prof]))
        rad = rr * (0.78 + 0.10 * rng.rand())
        px = rad * math.cos(ang)
        py = rad * math.sin(ang)
        out = np.array([math.cos(ang), math.sin(ang), 0.0])
        up = np.array([0.0, 0.0, 1.0])
        d = out * 0.74 + up * 0.62
        d /= np.linalg.norm(d)
        if k % 3 == 0:
            # kleiner Fächer-Ast
            hh = height * (0.30 + 0.18 * rng.rand()) * tuft_scale
            base_p = np.array([px, py, max(zz - 0.08 * height, 0.08 * height)])
            pts = np.array([base_p, base_p + d * hh * 0.5, base_p + d * hh + out * 0.08 * hh])
            radii = np.array([0.10 * height, 0.075 * height, 0.030 * height])
            _add_tube(mb, pts, radii, 5, 0.75, (0.0, 1.0, 0.0), "Coral_Body", "Coral_Emit", tip_frac=0.4, seed=seed + k)
        else:
            hh = height * (0.22 + 0.16 * rng.rand()) * tuft_scale
            rr2 = height * (0.055 + 0.035 * rng.rand()) * tuft_scale
            base_p = np.array([px, py, max(zz - 0.10 * height, 0.08 * height)])
            _add_coral_tube(mb, base_p, d, hh, rr2, seed + 50 + k, nth=8, nz=4, bend=out * 0.08 * hh,
                            inner_depth=0.5, flare=1.10)
    return mb


def build_kelp(height, n_blades, seed, width=0.34, sway=1.0, nth_sides=4):
    """Kelp: langer, schmaler, leicht geschwungener Buendel aus Baendern (fuer Vertex-Sway)."""
    mb = MeshBuilder()
    rng = np.random.RandomState(seed)
    # Wurzelfuss (Holdfast)
    _add_tube(mb, np.array([[0.0, 0.0, -0.10], [0.0, 0.0, 0.18], [0.0, 0.0, 0.42]]),
              np.array([0.34, 0.27, 0.13]), 8, 1.0, (0.0, 1.0, 0.0), "Kelp", None, 0.0, seed=seed)
    for b in range(n_blades):
        # Startpunkt am Fuss
        a0 = 2.0 * math.pi * b / n_blades + 0.5 * rng.rand()
        r0 = 0.05 + 0.22 * rng.rand()
        bx, by = r0 * math.cos(a0), r0 * math.sin(a0)
        # Richtung des Bogens (Schwenkebene)
        phi = a0 + 0.7 * (rng.rand() - 0.5)
        sx, sy = math.cos(phi), math.sin(phi)       # Schaukelrichtung
        hb = height * (0.70 + 0.30 * rng.rand()) if b > 0 else height
        if b == 0:
            hb = height
        amp = sway * (0.35 + 0.55 * rng.rand()) * (0.6 + 0.4 * hb / height)
        phase = rng.rand() * 2.0 * math.pi
        ph2 = rng.rand() * 2.0 * math.pi
        nseg = 16 if height > 10 else 13
        ts = np.linspace(0.0, 1.0, nseg + 1)
        # Pfad: sanfte S-Kurve + leichte Gesamtrueckneigung
        lat = (amp * np.sin(ts * math.pi * 1.15 + phase) * ts ** 1.15
               + amp * 0.45 * np.sin(ts * math.pi * 2.3 + ph2) * ts ** 1.6
               + 0.35 * amp * ts ** 2.0)
        zz = 0.04 + (hb - 0.04) * ts
        # Breite: schmal am Fuss, breit in der Mitte, spitz zulaufend
        wprof = width * (0.30 + 0.70 * np.sin(np.clip(ts, 0, 1) ** 0.8 * math.pi) ** 0.7) * (1.0 - 0.82 * smoothstep(0.70, 1.0, ts))
        wprof = np.maximum(wprof, 0.018)
        thick = 0.030 + 0.012 * np.sin(ts * math.pi)
        tw = (0.9 * (rng.rand() - 0.5)) * ts * 2.0 + 0.3 * (rng.rand() - 0.5)
        # Bogenpunkte
        cx = bx + sx * lat
        cy = by + sy * lat
        C = np.stack([cx, cy, zz], axis=-1)
        tang = np.gradient(C, ts, axis=0)
        tang /= np.maximum(np.linalg.norm(tang, axis=1, keepdims=True), 1e-9)
        Wref = np.array([sx, sy, 0.0])
        rings = np.zeros((nseg + 1, 4, 3))
        for i in range(nseg + 1):
            T = tang[i]
            Wv = Wref - T * np.dot(Wref, T)
            nw = np.linalg.norm(Wv)
            if nw < 1e-5:
                Wv = np.cross(T, np.array([0.0, 0.0, 1.0]))
                nw = np.linalg.norm(Wv)
            Wv /= max(nw, 1e-9)
            Nv = np.cross(T, Wv)
            ct, st = math.cos(tw[i]), math.sin(tw[i])
            W2 = Wv * ct + Nv * st
            N2 = Nv * ct - Wv * st
            hw = 0.5 * wprof[i]
            ht = 0.5 * thick[i]
            rings[i, 0] = C[i] + W2 * hw
            rings[i, 1] = C[i] + N2 * ht
            rings[i, 2] = C[i] - W2 * hw
            rings[i, 3] = C[i] - N2 * ht
        # Winding: W x N = ?  Wv, Nv = T x Wv; Wv x Nv = Wv x (T x Wv) = T -> (W,N,T) rechtshaendig
        idx = np.zeros((nseg + 1, 4), dtype=int)
        for i in range(nseg + 1):
            for j in range(4):
                idx[i, j] = mb.add_vert(rings[i, j], (j / 4.0, float(ts[i]) * hb / 2.0))
        for i in range(nseg):
            for j in range(4):
                j2 = (j + 1) % 4
                mb.add_face((int(idx[i, j]), int(idx[i, j2]), int(idx[i + 1, j2]), int(idx[i + 1, j])), "Kelp")
        # Spitze
        it = mb.add_vert(C[-1] + tang[-1] * 0.10, (0.5, hb / 2.0 + 0.05))
        for j in range(4):
            j2 = (j + 1) % 4
            mb.add_face((int(idx[-1, j]), int(idx[-1, j2]), it), "Kelp")
        # Fuss (im Holdfast)
        ib = mb.add_vert(C[0] - tang[0] * 0.10, (0.5, 0.0))
        for j in range(4):
            j2 = (j + 1) % 4
            mb.add_face((ib, int(idx[0, j2]), int(idx[0, j])), "Kelp")
    return mb


FLORA_BUILDERS = {
    "coral_fan_a": lambda: build_coral_fan(1.6, 1.75, seed=811, levels=3, branches=2, trunk_r=0.075, nth=5),
    "coral_fan_b": lambda: build_coral_fan(2.4, 2.9, seed=821, levels=4, branches=2, trunk_r=0.10, nth=6),
    "coral_tube_a": lambda: build_coral_tube_cluster(1.2, 5, seed=831, tube_r=0.135, spread=0.52, nth=10, nz=6),
    "coral_tube_b": lambda: build_coral_tube_cluster(2.2, 7, seed=841, tube_r=0.150, spread=0.55, nth=12, nz=8),
    "coral_rock_a": lambda: build_coral_rock(1.0, seed=851, R=0.56, n_tufts=8, tuft_scale=0.60, second_dome=False),
    "coral_rock_b": lambda: build_coral_rock(2.2, seed=861, R=1.05, n_tufts=12, tuft_scale=1.0, second_dome=True),
    "kelp_a": lambda: build_kelp(8.0, 6, seed=871, width=0.34, sway=0.95),
    "kelp_b": lambda: build_kelp(14.0, 8, seed=881, width=0.42, sway=1.35),
}
FLORA_NAMES = ["coral_fan_a", "coral_fan_b", "coral_tube_a", "coral_tube_b", "coral_rock_a", "coral_rock_b", "kelp_a", "kelp_b"]


# ============================================================================
# 10. Build: Assets bauen, GLBs exportieren, terrain_kit.blend speichern
# ============================================================================

ALL_ASSETS = (
    ["seabed", "seabed_col"]
    + [n for n in ["island_center", "island_a", "island_b", "island_c"] for n in (n, n + "_col")]
    + ROCK_NAMES + ["sunken_rib"] + FLORA_NAMES
)

GALLERY = {
    # Blender-Koordinaten (x, y, z) fuer die Galerie im .blend (nur Anordnung, nicht Export)
    "seabed": (0.0, 0.0, 0.0), "seabed_col": (0.0, 0.0, 0.0),
    "island_center": (-320.0, 900.0, 0.0), "island_a": (30.0, 900.0, 0.0),
    "island_b": (330.0, 900.0, 0.0), "island_c": (640.0, 900.0, 0.0),
    "island_center_col": (-320.0, 900.0, 0.0), "island_a_col": (30.0, 900.0, 0.0),
    "island_b_col": (330.0, 900.0, 0.0), "island_c_col": (640.0, 900.0, 0.0),
    "spire_a": (-130.0, 1350.0, 0.0), "spire_b": (-95.0, 1350.0, 0.0), "spire_c": (-45.0, 1350.0, 0.0),
    "spire_d": (20.0, 1350.0, 0.0), "seastack_a": (72.0, 1350.0, 0.0), "seastack_b": (114.0, 1350.0, 0.0),
    "sunken_rib": (215.0, 1350.0, 0.0),
    "coral_fan_a": (-30.0, 1700.0, 0.0), "coral_fan_b": (-25.5, 1700.0, 0.0),
    "coral_tube_a": (-20.5, 1700.0, 0.0), "coral_tube_b": (-16.0, 1700.0, 0.0),
    "coral_rock_a": (-11.0, 1700.0, 0.0), "coral_rock_b": (-5.0, 1700.0, 0.0),
    "kelp_a": (3.0, 1700.0, 0.0), "kelp_b": (10.0, 1700.0, 0.0),
}


def _asset_meshes(only=None):
    """Liefert Liste (name, MeshBuilder, ist_kollision, sharp_deg)."""
    want = set(x for x in (only or "").split(",") if x)
    jobs = []

    def add(n, fn, col=False, sharp=38.0):
        if want and n not in want and "all" not in want:
            return
        jobs.append((n, fn, col, sharp))

    add("seabed", build_seabed, False, 44.0)
    add("seabed_col", build_seabed_collision, True, 44.0)
    for isn in ["island_center", "island_a", "island_b", "island_c"]:
        add(isn, (lambda n=isn: build_island(n)), False, 42.0)
        add(isn + "_col", (lambda n=isn: build_island_collision(n)), True, 50.0)
    for rn in ROCK_NAMES:
        add(rn, (lambda n=rn: build_rock_mesh(n)), False, 36.0)
    add("sunken_rib", build_sunken_rib, False, 36.0)
    for fn in FLORA_NAMES:
        add(fn, (lambda n=fn: FLORA_BUILDERS[n]()), False, 58.0)
    return jobs


def cmd_build(only=None, save_blend=True):
    import bpy
    import time
    t0 = time.time()
    clear_scene()
    os.makedirs(MODELS_DIR, exist_ok=True)
    os.makedirs(PREVIEW_DIR, exist_ok=True)
    os.makedirs(BLEND_DIR, exist_ok=True)
    vis_col = ensure_collection("Terrain_Kit")
    col_col = ensure_collection("Collision")
    jobs = _asset_meshes(only)
    report = {"generated_by": "tools/blender/build_terrain.py", "coordinate_note": "Godot (x,y,z) = Blender (x,z,-y); Bounds hier in Godot-Koordinaten", "assets": {}}
    for name, fn, is_col, sharp in jobs:
        t1 = time.time()
        mb = fn()
        col = col_col if is_col else vis_col
        ob = make_blender_object(name, mb, sharp_angle_deg=sharp, collection=col)
        out = os.path.join(MODELS_DIR, name + ".glb")
        export_glb(ob, out)
        loc = GALLERY.get(name, (0.0, 0.0, 0.0))
        ob.location = loc
        b = mb.bounds()
        report["assets"][name] = {
            "file": "assets/models/terrain/" + name + ".glb",
            "triangles": int(mb.tri_count()),
            "vertices": int(len(mb.verts)),
            "bounds_godot": {"min": [round(x, 2) for x in b["min"]], "max": [round(x, 2) for x in b["max"]]},
            "materials": {k: int(v) for k, v in mb.material_counts().items()},
            "bytes": int(os.path.getsize(out)),
            "collision": bool(is_col),
            "build_seconds": round(time.time() - t1, 2),
        }
        print("[build] %-18s tris=%6d verts=%6d mats=%s  (%.1fs)" % (
            name, mb.tri_count(), len(mb.verts), {k: v for k, v in mb.material_counts().items()}, time.time() - t1))
    if save_blend and not only:
        col_col.hide_viewport = True
        col_col.hide_render = True
        blend_path = os.path.join(BLEND_DIR, "terrain_kit.blend")
        bpy.ops.wm.save_as_mainfile(filepath=blend_path)
        report["blend"] = "assets/blender/terrain_kit.blend"
        print("[build] saved %s" % blend_path)
    report["total_seconds"] = round(time.time() - t0, 1)
    if not only:
        with open(os.path.join(PREVIEW_DIR, "terrain_build_report.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
    print("[build] done in %.1fs (%d assets)" % (time.time() - t0, len(jobs)))
    return report


# ============================================================================
# 11. Vorschau-Renderings (Cycles, aus den exportierten GLBs)
# ============================================================================

def _load_asset(name, at=(0.0, 0.0, 0.0), mats=None, rotz=0.0):
    objs = import_glb(os.path.join(MODELS_DIR, name + ".glb"), at=at, rot_z_deg=rotz)
    if mats is not None:
        assign_preview_materials(objs, mats)
    return objs


def _sunset_env(strength_sun=7.0, fill=1.0, sky_strength=0.95, exposure=0.18):
    setup_world(DEFAULT_SKY, strength=sky_strength,
                sun_glow=dict(dir=tuple(SUN_DIR_BLENDER), color="#FFE0B5", power=5.0, amount=0.92,
                              wide=0.24, wide_color="#FFDCB4"))
    add_sun(SUN_DIR_BLENDER, strength=strength_sun, color="#FFD0A0", angle_deg=2.0)
    add_area_light((70.0, 110.0, 60.0), (10.0, 0.0, 22.0), energy=620000.0 * fill, size=80.0, color="#BFE2EC")
    add_area_light((-80.0, 70.0, 35.0), (10.0, 0.0, 20.0), energy=260000.0 * fill, size=60.0, color="#FFD9B8")


ROCK_LINEUP_X = {"spire_a": -84.0, "spire_b": -58.0, "spire_c": -8.0, "spire_d": 42.0,
                 "seastack_a": 82.0, "seastack_b": 116.0}


def shot_rocks_lineup():
    clear_scene()
    mats = build_preview_materials("default", glow_strength=9.0)
    for name in ROCK_NAMES:
        _load_asset(name, at=(ROCK_LINEUP_X[name], 0.0, 0.0), mats=mats)
    add_water_plane()
    _sunset_env(strength_sun=7.0, fill=1.0)
    add_camera((34.0, 205.0, 19.0), (34.0, 0.0, 25.0), lens=27.0)
    render_preview("terrain_rocks_lineup", res=(1400, 800), samples=44, exposure=0.18)


def shot_rocks_closeup():
    clear_scene()
    mats = build_preview_materials("default", glow_strength=9.0)
    _load_asset("spire_d", at=(0.0, 0.0, 0.0), mats=mats)
    _load_asset("spire_c", at=(-34.0, 9.0, 0.0), mats=mats)
    _load_asset("seastack_a", at=(27.0, 6.0, 0.0), mats=mats)
    _load_asset("spire_b", at=(-56.0, -10.0, 0.0), mats=mats)
    add_water_plane()
    _sunset_env(strength_sun=7.5, fill=0.95)
    add_camera((3.0, 84.0, 13.0), (2.0, 0.0, 27.0), lens=29.0)
    render_preview("terrain_rocks_closeup", res=(1400, 800), samples=48, exposure=0.15)


def shot_islands_lineup():
    clear_scene()
    mats = build_preview_materials("island", glow_strength=4.6)
    _load_asset("island_center", at=(-96.0, 62.0, 0.0), mats=mats)
    _load_asset("island_b", at=(82.0, 88.0, 0.0), mats=mats)
    _load_asset("island_a", at=(-58.0, -108.0, 0.0), mats=mats)
    _load_asset("island_c", at=(128.0, -142.0, 0.0), mats=mats)
    add_water_plane()
    _sunset_env(strength_sun=7.6, fill=0.80)
    add_camera((16.0, 330.0, 34.0), (14.0, 0.0, 21.0), lens=22.0)
    render_preview("terrain_islands_lineup", res=(1400, 800), samples=44, exposure=0.18)


def shot_islands_top():
    clear_scene()
    mats = build_preview_materials("island", glow_strength=4.6)
    pos = {"island_center": (-285.0, 0.0), "island_a": (-92.0, 0.0), "island_b": (82.0, 0.0), "island_c": (258.0, 0.0)}
    for n, (x, y) in pos.items():
        _load_asset(n, at=(x, y, 0.0), mats=mats)
    # dunkle Unterwasser-Ebene als Hintergrund
    me = __import__("bpy").data.meshes.new("Backdrop")
    me.from_pydata([(-900, -500, -17.8), (900, -500, -17.8), (900, 500, -17.8), (-900, 500, -17.8)], [], [(0, 1, 2, 3)])
    ob = __import__("bpy").data.objects.new("Backdrop", me)
    __import__("bpy").context.scene.collection.objects.link(ob)
    bm = __import__("bpy").data.materials.new("BackdropMat")
    bm.use_nodes = True
    bs = bm.node_tree.nodes.get("Principled BSDF")
    bs.inputs["Base Color"].default_value = hex_rgba("#15323C")
    bs.inputs["Roughness"].default_value = 0.85
    me.materials.append(bm)
    setup_world([(0.00, "#0D2A36"), (0.3, "#2B6577"), (0.55, "#7FB9C2"), (0.8, "#BFD9D6"), (1.0, "#D6E2DA")],
                strength=0.8)
    add_sun((-0.5, -0.35, 0.62), strength=4.5, color="#FFE2C2", angle_deg=3.0)
    add_area_light((60.0, 80.0, 260.0), (0.0, 0.0, 0.0), energy=1.6e6, size=220.0, color="#DCEEF2")
    cam = add_camera((0.0, 0.0, 500.0), (0.0, 0.0, 0.0), lens=50.0)
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = 860.0
    cam.rotation_euler = (0.0, 0.0, 0.0)
    render_preview("terrain_islands_top", res=(1600, 720), samples=36, exposure=0.0)


def shot_sunken_rib():
    clear_scene()
    mats = build_preview_materials("default", glow_strength=3.6)
    _load_asset("sunken_rib", at=(0.0, 0.0, 0.0), mats=mats)
    import bpy
    # dunkler Schachtboden
    me = bpy.data.meshes.new("ShaftFloor")
    R = 190.0
    n = 48
    verts = [(0.0, 0.0, 0.0)]
    for i in range(n):
        a = 2.0 * math.pi * i / n
        rr = R * (1.0 + 0.12 * math.sin(3.0 * a + 0.4))
        verts.append((rr * math.cos(a), rr * math.sin(a), 0.0))
    faces = [(0, 1 + i, 1 + (i + 1) % n) for i in range(n)]
    me.from_pydata(verts, [], faces)
    me.update()
    fo = bpy.data.objects.new("ShaftFloor", me)
    bpy.context.scene.collection.objects.link(fo)
    fo.location = (0.0, 0.0, -0.6)
    fm = bpy.data.materials.new("ShaftFloorMat")
    fm.use_nodes = True
    nt = fm.node_tree
    bs = nt.nodes.get("Principled BSDF")
    bs.inputs["Base Color"].default_value = hex_rgba("#101A20")
    bs.inputs["Roughness"].default_value = 0.8
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (0.08, 0.08, 0.08)
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    nz = nt.nodes.new("ShaderNodeTexNoise")
    nz.inputs["Scale"].default_value = 3.0
    nz.inputs["Detail"].default_value = 8.0
    nt.links.new(mp.outputs["Vector"], nz.inputs["Vector"])
    rp = nt.nodes.new("ShaderNodeValToRGB")
    rp.color_ramp.elements[0].position = 0.3
    rp.color_ramp.elements[0].color = hex_rgba("#101C22")
    rp.color_ramp.elements[1].position = 0.75
    rp.color_ramp.elements[1].color = hex_rgba("#3C5860")
    nt.links.new(nz.outputs["Factor"], rp.inputs["Factor"])
    nt.links.new(rp.outputs["Color"], bs.inputs["Base Color"])
    bp = nt.nodes.new("ShaderNodeBump")
    bp.inputs["Strength"].default_value = 0.5
    nt.links.new(nz.outputs["Factor"], bp.inputs["Height"])
    nt.links.new(bp.outputs["Normal"], bs.inputs["Normal"])
    me.materials.append(fm)
    # Tiefsee-Ambiente
    setup_world([(0.00, "#07161E"), (0.30, "#0C2C3A"), (0.55, "#155267"), (0.80, "#1F7386"), (1.0, "#2C8C9A")],
                strength=0.75)
    add_area_light((-42.0, 62.0, 86.0), (0.0, 0.0, 20.0), energy=360000.0, size=45.0, color="#A8DCE0")
    add_area_light((52.0, -48.0, 40.0), (0.0, 0.0, 22.0), energy=200000.0, size=40.0, color="#FFC79C")
    add_sun((0.25, 0.35, 0.9), strength=1.1, color="#8FDCEC", angle_deg=6.0)
    add_camera((10.0, 92.0, 15.0), (0.0, 0.0, 19.0), lens=30.0)
    render_preview("terrain_sunken_rib", res=(1400, 800), samples=48, exposure=0.10)


def shot_seabed_overview():
    clear_scene()
    mats = build_seabed_preview_materials(glow_strength=1.25)
    _load_asset("seabed", at=(0.0, 0.0, 0.0), mats=mats)
    setup_world([(0.00, "#050D16"), (0.35, "#0A1C2E"), (0.60, "#143B52"), (0.82, "#2A6E84"), (1.0, "#4B90A2")],
                strength=0.34)
    add_sun(SUN_DIR_BLENDER, strength=3.8, color="#FFD8B0", angle_deg=1.6)
    add_area_light((260.0, 120.0, 240.0), (100.0, 200.0, -30.0), energy=0.9e6, size=260.0, color="#CDEAF2")
    add_camera((215.0, -95.0, 170.0), (105.0, 195.0, -30.0), lens=22.0)
    render_preview("terrain_seabed_overview", res=(1400, 800), samples=44, exposure=0.0)


def shot_seabed_shaft():
    clear_scene()
    mats = build_seabed_preview_materials(glow_strength=1.25)
    _load_asset("seabed", at=(0.0, 0.0, 0.0), mats=mats)
    setup_world([(0.00, "#050D16"), (0.35, "#0A1C2E"), (0.60, "#143B52"), (0.82, "#2A6E84"), (1.0, "#4B90A2")],
                strength=0.36)
    add_sun(SUN_DIR_BLENDER, strength=4.2, color="#FFD8B0", angle_deg=1.8)
    add_area_light((130.0, 150.0, 120.0), (55.0, 275.0, -55.0), energy=0.45e6, size=110.0, color="#CDEAF2")
    add_camera((128.0, 212.0, 30.0), (55.0, 275.0, -60.0), lens=23.0)
    render_preview("terrain_seabed_shaft", res=(1400, 800), samples=44, exposure=0.0)


def shot_seabed_trench():
    clear_scene()
    mats = build_seabed_preview_materials(glow_strength=1.25)
    _load_asset("seabed", at=(0.0, 0.0, 0.0), mats=mats)
    setup_world([(0.00, "#050D16"), (0.35, "#0A1C2E"), (0.60, "#143B52"), (0.82, "#2A6E84"), (1.0, "#4B90A2")],
                strength=0.38)
    add_sun(SUN_DIR_BLENDER, strength=4.2, color="#FFD8B0", angle_deg=1.8)
    add_area_light((170.0, 110.0, 120.0), (185.0, 200.0, -16.0), energy=0.65e6, size=130.0, color="#CDEAF2")
    add_camera((78.0, 70.0, 112.0), (178.0, 200.0, -22.0), lens=21.0)
    render_preview("terrain_seabed_trench_coral", res=(1400, 800), samples=44, exposure=0.0)


def shot_flora():
    clear_scene()
    mats = build_preview_materials("flora", glow_strength=9.0)
    # Sandboden
    import bpy
    bpy.ops.mesh.primitive_plane_add(size=60.0, location=(0.0, 0.0, 0.0))
    ground = bpy.context.object
    ground.data.materials.append(mats["Seabed_Sand"])
    pos = {
        "coral_fan_a": (-3.9, 0.8, 0.0), "coral_fan_b": (-1.7, -0.2, 0.0),
        "coral_tube_a": (0.5, 0.9, 0.0), "coral_tube_b": (2.4, 0.1, 0.0),
        "coral_rock_a": (-5.4, 2.2, 0.0), "coral_rock_b": (4.9, 2.0, 0.0),
        "kelp_a": (-2.0, -3.6, 0.0), "kelp_b": (2.2, -4.0, 0.0),
    }
    for n, (x, y, z) in pos.items():
        _load_asset(n, at=(x, y, z), mats=mats, rotz=(hash(n) % 50) - 25)
    setup_world([(0.00, "#0E4A57"), (0.25, "#1E7F8E"), (0.50, "#4FB3BC"), (0.75, "#9FDDE0"), (1.0, "#D8F0EA")],
                strength=0.85, sun_glow=dict(dir=(0.35, 0.55, 0.76), color="#FFF0D0", power=6.0, amount=0.8, wide=0.2))
    add_sun((0.35, 0.55, 0.76), strength=6.0, color="#FFF1D6", angle_deg=4.0)
    add_area_light((-6.0, 7.0, 10.0), (0.0, 0.0, 2.0), energy=9000.0, size=8.0, color="#BFEAF0")
    add_camera((0.6, 21.5, 7.2), (0.5, 0.0, 5.2), lens=26.0)
    render_preview("terrain_flora", res=(1400, 800), samples=48, exposure=0.15)


def shot_world_mock():
    """Gesamtmock der Godot-Platzierung (nur zur Integration; Platzierung obliegt Godot)."""
    clear_scene()
    mats = build_preview_materials("island", glow_strength=5.5)
    islands = {"island_center": (0.0, -20.0), "island_a": (-240.0, -60.0), "island_b": (250.0, -40.0),
               "island_c": (-330.0, -240.0)}
    for n, (gx, gz) in islands.items():
        _load_asset(n, at=(gx, -gz, 0.0), mats=mats)
    rocks = {"spire_a": (228.0, 88.0), "spire_b": (150.0, 118.0), "spire_c": (165.0, 70.0),
             "spire_d": (195.0, 30.0), "seastack_a": (-135.0, 95.0), "seastack_b": (-162.0, 126.0)}
    for n, (gx, gz) in rocks.items():
        _load_asset(n, at=(gx, -gz, 0.0), mats=mats, rotz=(int(gx) % 40) - 20)
    add_water_plane()
    _sunset_env(strength_sun=7.4, fill=0.85)
    add_camera((45.0, -360.0, 26.0), (40.0, 0.0, 22.0), lens=23.0)
    render_preview("terrain_world_mock", res=(1400, 800), samples=44, exposure=0.18)


SHOTS = {
    "terrain_rocks_lineup": shot_rocks_lineup,
    "terrain_rocks_closeup": shot_rocks_closeup,
    "terrain_islands_lineup": shot_islands_lineup,
    "terrain_islands_top": shot_islands_top,
    "terrain_sunken_rib": shot_sunken_rib,
    "terrain_seabed_overview": shot_seabed_overview,
    "terrain_seabed_shaft": shot_seabed_shaft,
    "terrain_seabed_trench_coral": shot_seabed_trench,
    "terrain_flora": shot_flora,
    "terrain_world_mock": shot_world_mock,
}
SHOT_ORDER = ["terrain_rocks_lineup", "terrain_rocks_closeup", "terrain_islands_lineup", "terrain_islands_top",
              "terrain_sunken_rib", "terrain_seabed_overview", "terrain_seabed_shaft",
              "terrain_seabed_trench_coral", "terrain_flora", "terrain_world_mock"]


def cmd_preview(only=None):
    want = [x for x in (only or "").split(",") if x]
    for tag in SHOT_ORDER:
        if want and tag not in want:
            continue
        if not os.path.exists(os.path.join(MODELS_DIR, "seabed.glb")):
            raise SystemExit("GLBs fehlen - zuerst --mode build")
        print("[preview] === %s ===" % tag)
        SHOTS[tag]()


# ============================================================================
# 12. Validierung (reines Python, liest die exportierten GLBs)
# ============================================================================

def _read_glb(path):
    data = open(path, "rb").read()
    magic, ver, total = struct.unpack("<4sII", data[:12])
    if magic != b"glTF":
        raise ValueError("kein GLB: %s" % path)
    off = 12
    js = None
    binc = b""
    while off < total:
        clen, ctype = struct.unpack("<I4s", data[off:off + 8])
        off += 8
        chunk = data[off:off + clen]
        off += clen
        if ctype == b"JSON":
            js = json.loads(chunk.decode("utf-8"))
        elif ctype[:3] == b"BIN":
            binc = chunk
    return js, binc


def _accessor_array(js, binc, idx):
    acc = js["accessors"][idx]
    bv = js["bufferViews"][acc["bufferView"]]
    off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    count = acc["count"]
    ctype = {5126: np.float32, 5123: np.uint16, 5125: np.uint32, 5121: np.uint8}[acc["componentType"]]
    ncomp = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[acc["type"]]
    isz = np.dtype(ctype).itemsize
    stride = bv.get("byteStride", ncomp * isz)
    if stride == ncomp * isz:
        arr = np.frombuffer(binc, dtype=ctype, count=count * ncomp, offset=off).reshape(count, ncomp)
    else:
        arr = np.stack([np.frombuffer(binc, dtype=ctype, count=ncomp, offset=off + i * stride) for i in range(count)])
    return arr


def glb_info(path):
    js, binc = _read_glb(path)
    info = {"path": path, "bytes": int(os.path.getsize(path)), "nodes": [n.get("name", "?") for n in js.get("nodes", [])],
            "meshes": [], "materials": [m.get("name") for m in js.get("materials", [])],
            "cameras": len(js.get("cameras", [])), "animations": len(js.get("animations", [])),
            "lights": len(js.get("extensions", {}).get("KHR_lights_punctual", {}).get("lights", [])),
            "tris": 0, "verts": 0, "material_tris": {}, "positions": []}
    for me in js.get("meshes", []):
        for prim in me["primitives"]:
            pos = _accessor_array(js, binc, prim["attributes"]["POSITION"]).astype(np.float64)
            idx = _accessor_array(js, binc, prim["indices"]).reshape(-1)
            mat = "?"
            if "material" in prim:
                mat = js["materials"][prim["material"]].get("name", "?")
            tris = len(idx) // 3
            info["tris"] += tris
            info["verts"] += len(pos)
            info["material_tris"][mat] = info["material_tris"].get(mat, 0) + tris
            info["positions"].append(pos)
    if info["positions"]:
        P = np.concatenate(info["positions"], axis=0)
        info["P"] = P
        info["bounds"] = {"min": [round(float(v), 2) for v in P.min(axis=0)], "max": [round(float(v), 2) for v in P.max(axis=0)]}
    else:
        P = np.zeros((0, 3))
        info["P"] = P
        info["bounds"] = None
    info["has_uv"] = any("TEXCOORD_0" in prim["attributes"] for me in js.get("meshes", []) for prim in me["primitives"])
    info["has_normals"] = any("NORMAL" in prim["attributes"] for me in js.get("meshes", []) for prim in me["primitives"])
    info["extensions"] = list(js.get("extensionsUsed", []))
    return info


def cmd_validate():
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None
    infos = {}
    checks = []

    def chk(name, ok, detail):
        checks.append({"check": name, "ok": bool(ok), "detail": str(detail)})

    for name in ALL_ASSETS:
        p = os.path.join(MODELS_DIR, name + ".glb")
        if not os.path.exists(p):
            chk("file:" + name, False, "fehlt")
            continue
        infos[name] = glb_info(p)
    # --- Grundlegende GLB-Hygiene
    for name, inf in infos.items():
        mats_ok = all(m in TERRAIN_MATERIALS for m in inf["material_tris"].keys())
        chk(name + ":materialien", mats_ok, inf["material_tris"])
        chk(name + ":keine_kamera_licht_anim", inf["cameras"] == 0 and inf["lights"] == 0 and inf["animations"] == 0,
            "cam=%d lights=%d anim=%d" % (inf["cameras"], inf["lights"], inf["animations"]))
        chk(name + ":uv_normals", inf["has_uv"] and inf["has_normals"], "uv=%s normals=%s" % (inf["has_uv"], inf["has_normals"]))
        chk(name + ":ein_knoten", len(inf["nodes"]) == 1, inf["nodes"])
    # --- Dreiecksbudgets
    budget = {
        "seabed": (None, 90000), "seabed_col": (None, 8000),
        "island_center": (6000, 15000), "island_a": (6000, 15000), "island_b": (6000, 15000), "island_c": (6000, 15000),
        "island_center_col": (None, 5000), "island_a_col": (None, 5000), "island_b_col": (None, 5000), "island_c_col": (None, 5000),
        "sunken_rib": (2000, 16000),
    }
    for rn in ROCK_NAMES:
        budget[rn] = (2000, 8000)
    for fn in FLORA_NAMES:
        budget[fn] = (300, 2500)
    for name, (lo, hi) in budget.items():
        if name in infos:
            t = infos[name]["tris"]
            chk(name + ":budget", (lo is None or t >= lo) and t <= hi, "tris=%d (erlaubt %s..%d)" % (t, lo, hi))
    # --- Seeboden: Tiefenproben aus den exportierten Vertices
    if "seabed" in infos:
        P = infos["seabed"]["P"]
        x, y, z = P[:, 0], P[:, 1], P[:, 2]
        rs = np.hypot(x - SHAFT_CENTER[0], z - SHAFT_CENTER[1])
        rt = np.hypot(x - TRENCH_CENTER[0], z - TRENCH_CENTER[1])
        rsh = np.hypot(x - SHELF_CENTER[0], z - SHELF_CENTER[1])
        chk("seabed:ausdehnung", abs(x.min() + 520) < 0.6 and abs(x.max() - 520) < 0.6 and abs(z.min() + 470) < 0.6 and abs(z.max() - 430) < 0.6,
            "x[%.1f,%.1f] z[%.1f,%.1f]" % (x.min(), x.max(), z.min(), z.max()))
        chk("seabed:alles_unter_wasser", y.max() <= -5.5, "max y=%.2f (<= -5.5)" % y.max())
        m = rs <= 27.6
        chk("seabed:schachtboden_-130", m.sum() > 100 and y[m].max() <= -128.6 and y[m].min() >= -132.0,
            "r<=27.6: n=%d y[%.2f,%.2f] mean %.2f" % (m.sum(), y[m].min(), y[m].max(), y[m].mean()))
        ymin = float(y.min())
        chk("seabed:schacht_tief_genug_fuer_-100m", ymin <= -129.0 and rs[np.argmin(y)] <= 28.0,
            "global min y=%.2f bei r=%.1f" % (ymin, float(rs[np.argmin(y)])))
        m = (rs >= 60.0) & (rs <= 70.0)
        chk("seabed:schacht_kranz_-14", m.sum() > 50 and y[m].min() >= -16.8, "r 60..70: y[%.2f,%.2f] mean %.2f" % (y[m].min(), y[m].max(), y[m].mean()))
        rim_r = float(rs[(y < -15.5) & (rs < 66.0)].max())
        chk("seabed:schacht_radius_ca_55", 50.0 <= rim_r <= 59.5, "Funnel-Rand max r=%.1f m (Ziel ~55 +-4)" % rim_r)
        m = rt <= 50.0
        chk("seabed:graben_kern_-40", m.sum() > 50 and y[m].min() >= -41.6 and y[m].max() <= -38.6,
            "r<=50: n=%d y[%.2f,%.2f] mean %.2f" % (m.sum(), y[m].min(), y[m].max(), y[m].mean()))
        # Grabenradius ~100 m: Radialproben (S/O/N bei r=85 und r=105)
        probes = {}
        for lbl, px, pz in [("S85", 270.0, -250.0), ("E85", 355.0, -165.0), ("N85", 270.0, -80.0),
                            ("S105", 270.0, -270.0), ("W105", 165.0, -165.0), ("N105", 270.0, -60.0)]:
            mm = np.hypot(x - px, z - pz) <= 9.0
            probes[lbl] = round(float(y[mm].mean()), 2) if mm.sum() > 0 else None
        chk("seabed:graben_radius_ca_100",
            all(probes[k] is not None and -28.5 <= probes[k] <= -19.0 for k in ("S85", "E85", "N85"))
            and all(probes[k] is not None and -17.0 <= probes[k] <= -13.0 for k in ("S105", "W105", "N105")),
            "r=85: S %s E %s N %s | r=105: S %s W %s N %s (y)" % (probes["S85"], probes["E85"], probes["N85"], probes["S105"], probes["W105"], probes["N105"]))
        # Tauchkorridor G3 -> G4 -> G5 (Becken unter der Strecke fuer Abtauchen auf -18 m)
        dmin, smin = route_coords(x, z)
        mc = (dmin <= 28.0) & (smin >= 120.0) & (smin <= 280.0)
        chk("seabed:tauchkorridor_G3_G4_G5", mc.sum() > 100 and y[mc].max() <= -21.0,
            "Korridor d<=28 m, s 120..280: n=%d y max %.2f (Boot faehrt -18 m)" % (mc.sum(), y[mc].max()))
        mc2 = (dmin <= 28.0) & (smin > 280.0) & (smin <= 305.0)
        chk("seabed:korridor_auslauf_G5", mc2.sum() > 20 and y[mc2].max() <= -17.5, "s 280..305: y max %.2f" % y[mc2].max())
        m = (rsh <= 28.0) & (rs > 66.0) & (rt > 60.0)
        chk("seabed:korallenzone_-6_bis_-8", m.sum() > 20 and y[m].max() <= -5.5 and y[m].min() >= -8.6,
            "r<=28: y[%.2f,%.2f] mean %.2f" % (y[m].min(), y[m].max(), y[m].mean()))
        m = (rs > 66.0) & (rt > 126.0) & (rsh > 84.0) & (dmin > 64.0)
        chk("seabed:basis_-14_plusminus_2", m.sum() > 1000 and abs(y[m].mean() + 14.0) < 0.8 and y[m].min() > -16.6 and y[m].max() < -11.4,
            "aussen: mean %.2f y[%.2f,%.2f]" % (y[m].mean(), y[m].min(), y[m].max()))
    if "seabed_col" in infos:
        P = infos["seabed_col"]["P"]
        x, y, z = P[:, 0], P[:, 1], P[:, 2]
        rs = np.hypot(x - SHAFT_CENTER[0], z - SHAFT_CENTER[1])
        rt = np.hypot(x - TRENCH_CENTER[0], z - TRENCH_CENTER[1])
        dmin, smin = route_coords(x, z)
        chk("seabed_col:schacht_tief", y.min() <= -129.0 and rs[np.argmin(y)] <= 30.0, "min y=%.2f" % y.min())
        m = rt <= 50.0
        chk("seabed_col:graben_kern_-40", m.sum() > 10 and y[m].min() <= -38.0 and y[m].max() <= -36.0,
            "r<=50: n=%d y[%.2f,%.2f] mean %.2f" % (m.sum(), y[m].min(), y[m].max(), y[m].mean()))
        mc = (dmin <= 26.0) & (smin >= 120.0) & (smin <= 280.0)
        chk("seabed_col:tauchkorridor", mc.sum() > 50 and y[mc].max() <= -20.5,
            "Korridor d<=26 m, s 120..280: n=%d y max %.2f (Boot auf -18 m)" % (mc.sum(), y[mc].max()))
        mr = (rt >= 98.0) & (rt <= 120.0) & (dmin > 40.0)
        chk("seabed_col:graben_radius", y[rt <= 85.0].max() <= -20.0 and abs(y[mr].mean() + 14.0) <= 1.2 and y[mr].max() <= -11.5,
            "max y r<=85: %.2f | Rand r 98..120 (abseits Korridor): mean y %.2f, max %.2f" % (y[rt <= 85.0].max(), y[mr].mean(), y[mr].max()))
        mc0 = (dmin <= 26.0) & (smin >= 100.0) & (smin < 120.0)
        chk("seabed_col:korridor_anstieg", mc0.sum() > 0 and y[mc0].max() <= -20.0,
            "s 100..120: y max %.2f" % y[mc0].max())
        m = rs <= 26.5
        chk("seabed_col:schacht_frei_bis_-100", y[m].max() <= -126.0, "max y r<=26.5: %.2f (Boot bis -100 m)" % y[m].max())
    # --- Inseln
    for isn in ["island_center", "island_a", "island_b", "island_c"]:
        spec = ISLAND_SPECS[isn]
        if isn in infos:
            P = infos[isn]["P"]
            x, y, z = P[:, 0], P[:, 1], P[:, 2]
            land = y > 0.3
            wx = x[land].max() - x[land].min()
            wz = z[land].max() - z[land].min()
            tx, tz = spec["target"]
            chk(isn + ":landflaeche", abs(wx - tx) / tx < 0.12 and abs(wz - tz) / tz < 0.12, "land %.0fx%.0f m (Ziel %.0fx%.0f)" % (wx, wz, tx, tz))
            chk(isn + ":max_hoehe", abs(y.max() - spec["max_h"]) <= 0.6, "max y=%.2f (Ziel %.1f)" % (y.max(), spec["max_h"]))
            chk(isn + ":sockel_unter_wasser", y.min() <= -15.5, "min y=%.1f" % y.min())
        colp = isn + "_col"
        if colp in infos:
            Pc = infos[colp]["P"]
            hf_target = spec["max_h"] - spec["crag_rise"]
            chk(colp + ":max_hoehe_nah", hf_target - 3.5 <= Pc[:, 1].max() <= hf_target + 0.5,
                "max y=%.1f (Heightfield-Ziel %.1f, visuelles Maximum %.1f inkl. Gipfelfelsen)" % (Pc[:, 1].max(), hf_target, spec["max_h"]))
        else:
            chk(colp + ":vorhanden", False, "fehlt")
    # --- Felsen & Rippe
    rock_h = {"spire_a": 55.0, "spire_b": 38.0, "spire_c": 48.0, "spire_d": 75.0, "seastack_a": 28.0, "seastack_b": 18.0}
    for rn, hh in rock_h.items():
        if rn in infos:
            P = infos[rn]["P"]
            x, y, z = P[:, 0], P[:, 1], P[:, 2]
            chk(rn + ":hoehe", abs(y.max() - hh) <= 0.8, "max y=%.2f (Ziel %.1f)" % (y.max(), hh))
            chk(rn + ":fuss_unter_wasser", y.min() <= -15.0 and y.min() >= -17.0, "min y=%.2f" % y.min())
            m = (y > -1.0) & (y < 1.0)
            r = np.hypot(x[m], z[m])
            chk(rn + ":wasserlinien_radius", r.max() > 5.0, "r wasserlinie mean %.1f max %.1f" % (r.mean(), r.max()))
    if "sunken_rib" in infos:
        P = infos["sunken_rib"]["P"]
        x, y, z = P[:, 0], P[:, 1], P[:, 2]
        chk("sunken_rib:hoehe_40", abs(y.max() - 40.0) <= 0.8, "max y=%.2f" % y.max())
        chk("sunken_rib:spannweite", 54.0 <= (x.max() - x.min()) <= 64.0, "Breite %.1f m; Fussmitten ~49 m" % (x.max() - x.min()))
        chk("sunken_rib:tiefe_20", 18.0 <= (z.max() - z.min()) <= 25.0, "Tiefe %.1f m" % (z.max() - z.min()))
        chk("sunken_rib:ursprung_boden", abs(y.min()) <= 6.5 and x.min() < -20 and x.max() > 20, "y[%.1f,%.1f]" % (y.min(), y.max()))
    # --- Flora
    flora_h = {"coral_fan_a": 1.6, "coral_fan_b": 2.4, "coral_tube_a": 1.2, "coral_tube_b": 2.2,
               "coral_rock_a": 1.0, "coral_rock_b": 2.2, "kelp_a": 8.0, "kelp_b": 14.0}
    for fn, hh in flora_h.items():
        if fn in infos:
            P = infos[fn]["P"]
            chk(fn + ":hoehe", abs(P[:, 1].max() - hh) <= 0.25, "max y=%.2f (Ziel %.1f)" % (P[:, 1].max(), hh))
            chk(fn + ":basis", P[:, 1].min() >= -0.6 and P[:, 1].min() <= 0.05, "min y=%.2f" % P[:, 1].min())
    # --- Report
    ok_all = all(c["ok"] for c in checks)
    out = {"ok": ok_all, "passed": sum(1 for c in checks if c["ok"]), "failed": sum(1 for c in checks if not c["ok"]),
           "assets": {n: {"tris": i["tris"], "verts": i["verts"], "materials": i["material_tris"], "bounds": i["bounds"],
                          "bytes": i["bytes"], "nodes": i["nodes"], "extensions": i["extensions"]} for n, i in infos.items()},
           "checks": checks}
    os.makedirs(PREVIEW_DIR, exist_ok=True)
    if not only:
        with open(os.path.join(PREVIEW_DIR, "terrain_validation.json"), "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2, ensure_ascii=False)
    # Ausgabe
    print("%-20s %8s %8s  %-46s %s" % ("Asset", "Tris", "Bytes", "Bounds (Godot x/y/z)", "Materialien"))
    for n in ALL_ASSETS:
        if n not in infos:
            print("%-20s FEHLT" % n)
            continue
        i = infos[n]
        b = i["bounds"]
        print("%-20s %8d %8d  x[%6.1f,%6.1f] y[%6.1f,%6.1f] z[%6.1f,%6.1f]  %s" % (
            n, i["tris"], i["bytes"], b["min"][0], b["max"][0], b["min"][1], b["max"][1], b["min"][2], b["max"][2],
            ",".join("%s:%d" % (k, v) for k, v in i["material_tris"].items())))
    print("\nChecks: %d bestanden, %d fehlgeschlagen" % (out["passed"], out["failed"]))
    for c in checks:
        if not c["ok"]:
            print("  FAIL %-40s %s" % (c["check"], c["detail"]))
    return out


# ============================================================================
# 13. Bathymetrische Karte & Bildbeschriftung (PIL)
# ============================================================================

def _font(size):
    from PIL import ImageFont
    for cand in ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Helvetica.ttc",
                 "/Library/Fonts/Arial.ttf"):
        if os.path.exists(cand):
            try:
                return ImageFont.truetype(cand, size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def _depth_stops():
    return [(-136.0, "#1B1444"), (-120.0, "#1F1B58"), (-96.0, "#1D2B70"), (-65.0, "#1B4B86"),
            (-40.0, "#1D6F9E"), (-24.0, "#1F93AC"), (-16.5, "#2A9FB0"), (-14.0, "#2FAEAF"),
            (-11.0, "#3EBDB9"), (-8.5, "#7FDCC8"), (-8.0, "#A6E7CF"), (-6.0, "#D9EAC6"), (-4.0, "#F2D9AE")]


def _depth_rgb(y):
    stops = _depth_stops()
    ys = np.array([s[0] for s in stops])
    cols = np.array([[int(s[1][i:i + 2], 16) for i in (1, 3, 5)] for s in stops], dtype=float)
    return np.stack([np.interp(y, ys, cols[:, c]) for c in range(3)], axis=-1)


def cmd_map():
    from PIL import Image, ImageDraw
    W, H = 1480, 1092
    img = Image.new("RGB", (W, H), (8, 15, 22))
    dr = ImageDraw.Draw(img)
    # Karte 1 px = 1 m: X [-520,520] -> 1040 px, Z [-470,430] -> 900 px
    mx0, my0, mw, mh = 200, 88, 1040, 900
    nx, nz = 521, 451
    gx = np.linspace(SEABED_MIN_X, SEABED_MAX_X, nx)
    gz = np.linspace(SEABED_MIN_Z, SEABED_MAX_Z, nz)
    XX, ZZ = np.meshgrid(gx, gz)
    HH = seabed_height(XX, ZZ)
    rgb = _depth_rgb(HH)
    # Hillshade (Licht von NW)
    gy_, gx_ = np.gradient(HH, gz, gx)
    az, alt = math.radians(315.0), math.radians(40.0)
    lx, ly, lz = math.cos(alt) * math.sin(az), math.cos(alt) * math.cos(az), math.sin(alt)
    nxv, nyv, nzv = -gx_, -gy_, np.ones_like(HH)
    nl = np.sqrt(nxv ** 2 + nyv ** 2 + nzv ** 2)
    shade = np.clip((nxv * lx + nyv * ly + nzv * lz) / nl, 0.0, 1.0)
    rgb = rgb * (0.68 + 0.55 * shade[..., None])
    rgb = np.clip(rgb, 0, 255).astype(np.uint8)
    for lvl in (-14.0, -20.0, -40.0, -65.0, -96.0, -122.0):
        band = np.abs(HH - lvl) < 0.26
        rgb[band] = (rgb[band] * 0.35 + np.array([245, 246, 235]) * 0.65).astype(np.uint8)
    im = Image.fromarray(rgb).resize((mw, mh), Image.BILINEAR)
    img.paste(im, (mx0, my0))

    def mp(x, z):
        return (mx0 + (x - SEABED_MIN_X) / (SEABED_MAX_X - SEABED_MIN_X) * mw,
                my0 + (z - SEABED_MIN_Z) / (SEABED_MAX_Z - SEABED_MIN_Z) * mh)

    f_tiny = _font(12)
    f_small = _font(14)
    f_lbl = _font(17)
    f_bold = _font(19)
    f_title = _font(30)
    # Gitter
    for xv in range(-500, 501, 100):
        p0, p1 = mp(xv, SEABED_MIN_Z), mp(xv, SEABED_MAX_Z)
        dr.line([p0, p1], fill=(255, 255, 255), width=1)
        dr.text((p0[0] - 14, my0 + mh + 9), str(xv), font=f_small, fill=(195, 208, 218))
    for zv in range(-400, 401, 100):
        p0, p1 = mp(SEABED_MIN_X, zv), mp(SEABED_MAX_X, zv)
        dr.line([p0, p1], fill=(255, 255, 255), width=1)
        dr.text((mx0 - 46, p0[1] - 8), str(zv), font=f_small, fill=(195, 208, 218))
    # Gitterlinien dezent nachzeichnen (über der Karte)
    for xv in range(-500, 501, 100):
        p0, p1 = mp(xv, SEABED_MIN_Z), mp(xv, SEABED_MAX_Z)
        dr.line([p0, p1], fill=(205, 235, 240), width=1)
    for zv in range(-400, 401, 100):
        p0, p1 = mp(SEABED_MIN_X, zv), mp(SEABED_MAX_X, zv)
        dr.line([p0, p1], fill=(205, 235, 240), width=1)
    # Tauchkorridor-Band G3 -> G4 -> G5
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    od.line([mp(x, z) for (x, z) in ROUTE_G3_G5], fill=(255, 232, 170, 70), width=64, joint="curve")
    img = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
    dr = ImageDraw.Draw(img)
    dr.rectangle([mx0, my0, mx0 + mw, my0 + mh], outline=(150, 190, 205), width=2)

    # Rennschleife
    mids = [(0, 250), (85, 248), (175, 235), (255, 204), (315, 150), (330, 0), (315, -95), (270, -165),
            (190, -212), (100, -230), (0, -242), (-95, -245), (-185, -218), (-255, -165), (-300, -80),
            (-320, 20), (-285, 130), (-190, 220), (-90, 242), (0, 250)]
    pts = [mp(x, z) for x, z in mids]
    dr.line(pts, fill=(255, 236, 184), width=4)
    dr.line(pts, fill=(255, 250, 226), width=2)
    gates = {"G0": (0, 250), "G1": (175, 235), "G2": (315, 150), "G3": (330, 0), "G4": (270, -165),
             "G5": (100, -230), "G6": (-95, -245), "G7": (-255, -165), "G8": (-320, 20), "G9": (-190, 220)}
    for g, (x, z) in gates.items():
        px, py = mp(x, z)
        col = (255, 140, 100) if g in ("G4", "G5") else (255, 236, 184)
        dr.ellipse([px - 6, py - 6, px + 6, py + 6], fill=col, outline=(20, 24, 30), width=2)
        dr.text((px + 10, py - 20), g, font=f_bold, fill=col, stroke_width=2, stroke_fill=(15, 22, 28))

    def ellipse_zone(cx, cz, r, col, width=3):
        px, py = mp(cx, cz)
        rx = r / (SEABED_MAX_X - SEABED_MIN_X) * mw
        ry = r / (SEABED_MAX_Z - SEABED_MIN_Z) * mh
        dr.ellipse([px - rx, py - ry, px + rx, py + ry], outline=col, width=width)
        return px, py

    def callout(text_lines, tx, ty, ax, ay, col):
        dr.line([(tx, ty), (ax, ay)], fill=col, width=2)
        dr.ellipse([ax - 4, ay - 4, ax + 4, ay + 4], fill=col)
        bb = dr.multiline_textbbox((0, 0), "\n".join(text_lines), font=f_bold if len(text_lines) == 1 else f_lbl, spacing=5)
        dr.rectangle([tx - 8, ty - 6, tx + (bb[2] - bb[0]) + 10, ty + (bb[3] - bb[1]) + 10], fill=(8, 15, 22), outline=col, width=1)
        dr.multiline_text((tx, ty), "\n".join(text_lines), font=f_lbl, fill=(240, 244, 236), spacing=5)

    c_sh, c_tr, c_sf = (110, 238, 255), (255, 150, 120), (150, 245, 200)
    # Tiefenauge
    px, py = ellipse_zone(SHAFT_CENTER[0], SHAFT_CENTER[1], 55, c_sh)
    ellipse_zone(SHAFT_CENTER[0], SHAFT_CENTER[1], 28, c_sh, width=2)
    callout(["TIEFENAUGE  (55, -275)", "Rand r = 55 m auf y = -14 m", "Terrassen bei y = -36 / -65 / -96 m", "Boden y = -130 m (r <= 28 m)"],
            500, 118, px - 16, py - 26, c_sh)
    # Korallenzone
    px2, py2 = ellipse_zone(SHELF_CENTER[0], SHELF_CENTER[1], 80, c_sf)
    callout(["KORALLENZONE G5  (95, -215)", "r = 80 m, angehoben auf y ~ -6 bis -8 m", "(nicht flacher als -5,5 m)"],
            455, 470, px2 - 62, py2 + 46, c_sf)
    # Graben G4 (erweitert) + Tauchkorridor
    px3, py3 = ellipse_zone(TRENCH_CENTER[0], TRENCH_CENTER[1], 100, c_tr)
    ellipse_zone(TRENCH_CENTER[0], TRENCH_CENTER[1], 54, c_tr, width=2)
    callout(["GRABEN G4  (270, -165)", "r ~ 100 m, Kern r <= 55 m auf y ~ -40 m", "Terrassen bei y ~ -31 / -22 m", "Tauchkorridor G3->G4->G5: -22 bis -25 m"],
            mx0 + mw - 380, 168, px3 + 14, py3 - 40, c_tr)
    # Titel
    dr.text((mx0, 20), "AETHERWAKE  ·  Seeboden-Bathymetrie", font=f_title, fill=(242, 238, 222))
    dr.text((mx0 + 600, 30), "Godot-Koordinaten: X nach Osten, Z nach Sueden  ·  Meter  ·  Gitter ca. 5 m, Schacht 2,5 m", font=f_small, fill=(160, 190, 200))
    dr.text((mx0 + mw // 2 - 52, my0 + mh + 26), "Godot X [m]", font=f_lbl, fill=(215, 224, 228))
    dr.text((mx0 - 104, my0 + mh // 2 - 16), "Godot Z", font=f_lbl, fill=(215, 224, 228))
    dr.text((mx0 - 104, my0 + mh // 2 + 6), "[m]", font=f_lbl, fill=(215, 224, 228))
    # Nordpfeil
    dr.polygon([(mx0 + 1000, my0 + 60), (mx0 + 988, my0 + 92), (mx0 + 1000, my0 + 82), (mx0 + 1012, my0 + 92)], fill=(240, 240, 225))
    dr.text((mx0 + 992, my0 + 96), "N (-Z)", font=f_small, fill=(240, 240, 225))
    # Farbskala
    stops = _depth_stops()
    y_lo, y_hi = -132.0, -6.0
    sx0, sy0, sw, sh = mx0 + mw + 42, my0 + 50, 28, mh - 170
    for i in range(sh):
        yy = y_hi - (y_hi - y_lo) * i / (sh - 1)
        c = [int(v) for v in _depth_rgb(np.array([yy]))[0]]
        dr.line([(sx0, sy0 + i), (sx0 + sw, sy0 + i)], fill=tuple(c))
    dr.rectangle([sx0, sy0, sx0 + sw, sy0 + sh], outline=(170, 195, 205), width=1)
    for yv in (-130, -100, -65, -40, -14, -8, -6):
        yy = sy0 + (y_hi - yv) / (y_hi - y_lo) * (sh - 1)
        dr.line([(sx0 + sw, yy), (sx0 + sw + 7, yy)], fill=(225, 232, 236), width=1)
        dr.text((sx0 + sw + 12, yy - 8), "%d m" % yv, font=f_small, fill=(225, 232, 236))
    dr.text((sx0 - 4, sy0 - 32), "Tiefe y", font=f_lbl, fill=(225, 232, 236))
    dr.text((mx0, H - 28), "Datenquelle: tools/blender/build_terrain.py (prozedurale Hoehenfunktion = seabed.glb / seabed_col.glb). Konturen: -14, -20, -40, -65, -96, -122 m.  Gelbes Band = Tauchkorridor G3->G4->G5 (Becken ca. -22 bis -25 m).",
            font=f_tiny, fill=(132, 162, 174))
    out = os.path.join(PREVIEW_DIR, "terrain_seabed_map.png")
    img.save(out)
    print("[map] %s" % out)


LABELS = {
    "terrain_rocks_lineup": [
        (0.190, 0.860, "seastack_b\n18 m"), (0.305, 0.860, "seastack_a\n28 m"), (0.460, 0.860, "spire_d\n75 m"),
        (0.640, 0.860, "spire_c\n48 m"), (0.775, 0.860, "spire_b\n38 m"), (0.915, 0.860, "spire_a\n55 m"),
    ],
    "terrain_islands_top": [
        (0.169, 0.935, "island_center\n170 × 110 m · Plateau 10–14 m · max 22 m"),
        (0.393, 0.935, "island_a\n180 × 120 m · Plateau 8–16 m · max 28 m"),
        (0.596, 0.935, "island_b\n130 × 90 m · Plateau 6–12 m · max 20 m"),
        (0.800, 0.935, "island_c\n200 × 140 m · Plateau 12–25 m · max 42 m"),
    ],
    "terrain_islands_lineup": [
        (0.285, 0.335, "island_a · 180 × 120 m\nmax 28 m"),
        (0.640, 0.335, "island_c · 200 × 140 m\nmax 42 m"),
        (0.240, 0.735, "island_center · 170 × 110 m\nmax 22 m"),
        (0.715, 0.735, "island_b · 130 × 90 m\nmax 20 m"),
    ],
}

CAPTIONS = {
    "terrain_flora": "Flora-Kit (1:1, Ursprung an der Basis, +Y hoch): coral_fan_a 1,6 m · coral_fan_b 2,4 m · coral_tube_a 1,2 m · coral_tube_b 2,2 m\ncoral_rock_a 1,0 m · coral_rock_b 2,2 m · kelp_a 8 m · kelp_b 14 m   (MultiMesh-taugliche Einzel-Meshes, 603–1.920 Dreiecke)",
    "terrain_sunken_rib": "sunken_rib · Spannweite 51 m (Fußmitten) / 59 m außen · Höhe 40 m · Tiefe 22,6 m · 11.590 Dreiecke\nUrsprung auf Bodenebene mittig zwischen den Füßen; Platzierung z. B. Godot (55, -130, -275) im Tiefenauge.",
    "terrain_seabed_overview": "seabed.glb · 1040 × 900 m · 87.416 Dreiecke · Tiefenfarbe = Bathymetrie (Vorschau-Material; in Godot ersetzt)\nTiefenauge (55,-275) auf -130 m · Graben G4 (270,-165): r≈100 m, Kern -40 m · Tauchkorridor G3→G4→G5 ca. -22 bis -25 m · Korallenzone G5 auf ca. -7 m · Basis -14 m ± 2 m",
    "terrain_seabed_shaft": "Tiefenauge bei Godot (55, -275): Rand r≈55 m auf -14 m, Terrassen bei y≈-37 / -67 / -99 m, Boden -130 m im Bereich r ≤ 28 m\nGlutadern (Rock_Glow) als schmale Ringe auf den Terrassen; Gitter im Schacht 2,5 m, im Übrigen ca. 5,2 m.",
    "terrain_seabed_trench_coral": "Links: Korallenzone G5 (95,-215), angehoben auf ca. -6 bis -8 m (r = 80 m). Rechts: Graben G4 (270,-165), r≈100 m, Kern r≤55 m auf -40 m, Terrassen bei ca. -31/-22 m.\nGelbes Band im Überblick = Tauchkorridor G3→G4→G5 (Becken ca. -22 bis -25 m). seabed_col.glb: 7.434 Dreiecke, Schacht + Graben + Korridor kollisionsfähig.",
    "terrain_world_mock": "Integrations-Mock (nur zur Maßstabsprüfung; Godot platziert die Assets): Inseln bei (0,-20), (-240,-60), (250,-40), (-330,-240);\nRosenstacheln bei (150–228, 30–126); Sea Stacks bei (-135,95)/(-162,126). Sonnenrichtung wie Spec.",
    "terrain_rocks_closeup": "Nahansicht: spire_d (75 m, Mitte), spire_c (48 m, links), seastack_a (28 m, links vorn), spire_b (38 m, rechts) —\nfacettierte Saeulen-Cluster mit Schichtbaenken, Graten und duennen Rock_Glow-Adern.",
}


def cmd_label():
    from PIL import Image, ImageDraw
    os.makedirs(PREVIEW_DIR, exist_ok=True)
    for tag in set(list(LABELS.keys()) + list(CAPTIONS.keys())):
        raw = _raw_path(tag)
        if not os.path.exists(raw):
            raw = os.path.join(PREVIEW_DIR, tag + ".png")
        if not os.path.exists(raw):
            continue
        img = Image.open(raw).convert("RGB")
        dr = ImageDraw.Draw(img)
        W, H = img.size
        f = _font(max(13, int(H * 0.024)))
        f2 = _font(max(12, int(H * 0.020)))
        fcap = _font(max(13, int(H * 0.019)))
        for (fx, fy, text) in LABELS.get(tag, []):
            lines = text.split("\n")
            x, y = int(fx * W), int(fy * H)
            for k, ln in enumerate(lines):
                ff = f if k == 0 else f2
                bb = dr.textbbox((0, 0), ln, font=ff)
                tw = bb[2] - bb[0]
                tx = x - tw // 2
                ty = y + k * int(H * 0.036)
                dr.text((tx, ty), ln, font=ff, fill=(252, 246, 232) if k == 0 else (188, 232, 240),
                        stroke_width=2, stroke_fill=(12, 22, 30))
        cap = CAPTIONS.get(tag)
        if cap:
            lines = cap.split("\n")
            y0 = H - 16 - len(lines) * int(H * 0.030)
            for k, ln in enumerate(lines):
                dr.text((18, y0 + k * int(H * 0.030)), ln, font=fcap, fill=(240, 236, 222),
                        stroke_width=2, stroke_fill=(8, 15, 22))
        out = os.path.join(PREVIEW_DIR, tag + ".png")
        img.save(out)
        print("[label] %s" % out)


# ============================================================================
# 14. CLI
# ============================================================================

def main():
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1:]
    else:
        argv = argv[1:]
    ap = argparse.ArgumentParser(description="AETHERWAKE Terrain-Kit Builder")
    ap.add_argument("--mode", default="build", choices=["build", "preview", "all", "validate", "map", "label"])
    ap.add_argument("--only", default="", help="kommagetrennte Asset-/Shot-Namen")
    args = ap.parse_args(argv)
    if args.mode == "build":
        cmd_build(args.only or None)
    elif args.mode == "preview":
        cmd_preview(args.only or None)
    elif args.mode == "all":
        cmd_build(None)
        cmd_preview(args.only or None)
    elif args.mode == "validate":
        out = cmd_validate()
        if not out["ok"]:
            sys.exit(1)
    elif args.mode == "map":
        cmd_map()
    elif args.mode == "label":
        cmd_label()


if __name__ == "__main__":
    main()
