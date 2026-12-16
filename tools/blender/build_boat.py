#!/usr/bin/env python3
"""
AETHERWAKE - NACRE-7 hero hydrojet boat (Arbeitspaket 6.1)
================================================================
Procedural Blender build script. Source of truth for:
  assets/models/boat.glb          (hero, 50-70k tris)
  assets/models/boat_lod1.glb     (LOD1, 15-20k tris)
  assets/blender/boat.blend
  artifacts/asset_previews/boat_*.png (preview renders)

Run (headless):
  /Applications/Blender.app/Contents/MacOS/Blender -b --factory-startup \
      -P tools/blender/build_boat.py -- [options]

Options:
  --draft              fast iteration: low samples, 1280x720, output to /tmp/boat_iter,
                       skip export/save
  --previews LIST      comma separated preview names or 'all' (default all), 'none'
  --samples N          Cycles samples (default 128)
  --res WxH            render resolution (default 1600x900)
  --engine cycles|eevee
  --no-render          skip previews
  --no-export          skip GLB export
  --no-save            skip .blend save
  --no-post            skip bloom post processing
  --cpu                force Cycles CPU

Coordinate convention (ASSET_SPEC section 2):
  Blender: +Y = bow / driving direction, +X = starboard, +Z = up.
  Origin on the waterline, amidships. glTF export (+Y up) maps Blender +Y to Godot -Z.
  Units: metres. LOA 8.60 m (y = -4.30 .. +4.30), beam 2.70 m, hull -0.70 m.

Material interface (ASSET_SPEC section 4): exactly the seven Boat_* names.
"""

import bpy
import bmesh
import math
import os
import sys
import json
import time
import subprocess
from bisect import bisect_right
from pathlib import Path

from mathutils import Vector, Matrix
import numpy as np

# ---------------------------------------------------------------------------
# Paths / constants
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parents[2]
ASSETS_MODELS = ROOT / "assets" / "models"
ASSETS_BLEND = ROOT / "assets" / "blender"
ASSETS_TEXTURES = ROOT / "assets" / "textures"
PREVIEW_DIR = ROOT / "artifacts" / "asset_previews"
PYTHON_BIN = "/opt/anaconda3/bin/python3"

GLOBAL_MATS = [
    "Boat_Hull", "Boat_Dark", "Boat_Glass", "Boat_Emit",
    "Boat_Interior", "Boat_Foil", "Boat_Thruster",
]

# sRGB hex -> linear RGB
def srgb_hex(h):
    h = h.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    return tuple(((v + 0.055) / 1.055) ** 2.4 if v > 0.04045 else v / 12.92 for v in c)


# ---------------------------------------------------------------------------
# Math helpers
# ---------------------------------------------------------------------------
def clamp(x, a=0.0, b=1.0):
    return a if x < a else (b if x > b else x)


def lerp(a, b, t):
    return a + (b - a) * t


def smoothstep(e0, e1, x):
    if e0 == e1:
        return 0.0 if x < e0 else 1.0
    t = clamp((x - e0) / (e1 - e0))
    return t * t * (3.0 - 2.0 * t)


def _pchip_slopes(xs, ys):
    n = len(xs)
    h = [xs[i + 1] - xs[i] for i in range(n - 1)]
    d = [(ys[i + 1] - ys[i]) / h[i] for i in range(n - 1)]
    m = [0.0] * n
    if n == 2:
        return [d[0], d[0]]
    for i in range(1, n - 1):
        if d[i - 1] * d[i] <= 0.0:
            m[i] = 0.0
        else:
            w1 = 2.0 * h[i] + h[i - 1]
            w2 = h[i] + 2.0 * h[i - 1]
            m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])

    def end_slope(h0, h1, d0, d1):
        m0 = ((2.0 * h0 + h1) * d0 - h0 * d1) / (h0 + h1)
        if m0 * d0 <= 0.0:
            m0 = 0.0
        elif d0 * d1 <= 0.0 and abs(m0) > 3.0 * abs(d0):
            m0 = 3.0 * d0
        return m0

    m[0] = end_slope(h[0], h[1], d[0], d[1])
    m[-1] = end_slope(h[-1], h[-2], d[-1], d[-2])
    return m


class Curve:
    """Monotone cubic Hermite (PCHIP) interpolation through (x, y) tables."""

    def __init__(self, pts):
        self.xs = [float(p[0]) for p in pts]
        self.ys = [float(p[1]) for p in pts]
        self.m = _pchip_slopes(self.xs, self.ys)

    def __call__(self, x):
        xs, ys, m = self.xs, self.ys, self.m
        if x <= xs[0]:
            return ys[0]
        if x >= xs[-1]:
            return ys[-1]
        i = bisect_right(xs, x) - 1
        h = xs[i + 1] - xs[i]
        t = (x - xs[i]) / h
        t2 = t * t
        t3 = t2 * t
        return ((2 * t3 - 3 * t2 + 1) * ys[i] + (t3 - 2 * t2 + t) * h * m[i]
                + (-2 * t3 + 3 * t2) * ys[i + 1] + (t3 - t2) * h * m[i + 1])


def sample_ys(y0, y1, n, weight):
    """Sample n stations between y0..y1, density proportional to weight(y)."""
    M = 3000
    xs = [y0 + (y1 - y0) * i / M for i in range(M + 1)]
    ws = [max(weight(x), 0.05) for x in xs]
    cum = [0.0]
    for i in range(M):
        cum.append(cum[-1] + 0.5 * (ws[i] + ws[i + 1]) * (xs[i + 1] - xs[i]))
    total = cum[-1]
    out = []
    j = 0
    for k in range(n):
        target = total * k / (n - 1)
        while j < M - 1 and cum[j + 1] < target:
            j += 1
        seg = cum[j + 1] - cum[j]
        f = 0.0 if seg <= 1e-12 else (target - cum[j]) / seg
        out.append(xs[j] + f * (xs[j + 1] - xs[j]))
    out[0] = y0
    out[-1] = y1
    return out


# ---------------------------------------------------------------------------
# Materials (palette-close PBR; Godot replaces the look by material name)
# ---------------------------------------------------------------------------
MATERIAL_SPECS = {
    "Boat_Hull": dict(hex="#D9D8D1", metallic=0.86, rough=0.24, coat=0.55, coat_rough=0.06),
    "Boat_Dark": dict(hex="#1B2228", metallic=0.72, rough=0.30, coat=0.35, coat_rough=0.08),
    "Boat_Glass": dict(hex="#123640", metallic=0.0, rough=0.038, ior=1.52, transmission=0.95, coat=0.85, coat_rough=0.025),
    "Boat_Emit": dict(hex="#0B3A40", emission="#36F2FF", emit_strength=8.0, metallic=0.0, rough=0.35),
    "Boat_Interior": dict(hex="#262B2D", metallic=0.08, rough=0.52, coat=0.1, coat_rough=0.2),
    "Boat_Foil": dict(hex="#16252B", metallic=0.86, rough=0.27, coat=0.45, coat_rough=0.07),
    "Boat_Thruster": dict(hex="#3B444A", metallic=1.0, rough=0.20, coat=0.3, coat_rough=0.06),
}


def create_materials():
    mats = {}
    for name in GLOBAL_MATS:
        spec = MATERIAL_SPECS[name]
        mat = bpy.data.materials.get(name)
        if mat is None:
            mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        nt = mat.node_tree
        bsdf = nt.nodes.get("Principled BSDF")
        if bsdf is None:
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            out = nt.nodes.get("Material Output") or nt.nodes.new("ShaderNodeOutputMaterial")
            nt.links.new(bsdf.outputs[0], out.inputs[0])
        col = srgb_hex(spec["hex"])
        bsdf.inputs["Base Color"].default_value = (*col, 1.0)
        bsdf.inputs["Metallic"].default_value = spec.get("metallic", 0.0)
        bsdf.inputs["Roughness"].default_value = spec.get("rough", 0.5)
        if "ior" in spec:
            bsdf.inputs["IOR"].default_value = spec["ior"]
        if "alpha" in spec:
            bsdf.inputs["Alpha"].default_value = spec["alpha"]
        if "transmission" in spec:
            bsdf.inputs["Transmission Weight"].default_value = spec["transmission"]
        if "coat" in spec:
            bsdf.inputs["Coat Weight"].default_value = spec["coat"]
            bsdf.inputs["Coat Roughness"].default_value = spec.get("coat_rough", 0.05)
        if "emission" in spec:
            bsdf.inputs["Emission Color"].default_value = (*srgb_hex(spec["emission"]), 1.0)
            bsdf.inputs["Emission Strength"].default_value = spec.get("emit_strength", 5.0)
        mat.use_backface_culling = False
        if name == "Boat_Glass":
            try:
                mat.surface_render_method = "DITHERED"
            except Exception:
                pass
            try:
                mat.blend_method = "BLEND"
            except Exception:
                pass
        mats[name] = mat
    return mats


# ---------------------------------------------------------------------------
# Mesh construction helpers
# ---------------------------------------------------------------------------
def _edge_key(a, b):
    return (a, b) if a < b else (b, a)


def _orient_shells_outward(bm):
    """Recalculate + force every closed shell to have positive signed volume (outward normals)."""
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.faces.ensure_lookup_table()
    bm.faces.index_update()
    visited = set()
    for f in bm.faces:
        if f.index in visited:
            continue
        stack = [f]
        visited.add(f.index)
        comp = []
        while stack:
            cf = stack.pop()
            comp.append(cf)
            for e in cf.edges:
                for nf in e.link_faces:
                    if nf.index not in visited:
                        visited.add(nf.index)
                        stack.append(nf)
        vol = 0.0
        for cf in comp:
            vs = [v.co for v in cf.verts]
            for i in range(1, len(vs) - 1):
                vol += vs[0].dot(vs[i].cross(vs[i + 1])) / 6.0
        if vol < 0.0:
            bmesh.ops.reverse_faces(bm, faces=comp)


def build_object(name, verts, faces, fmats, coll, sharp_angle=38.0, sharp_material=True,
                 smooth=True, default_mat="Boat_Hull", extra_sharp_edges=None,
                 fix_normals=True, merge_dist=0.0, origin=None):
    """Create a mesh object from raw arrays, assign materials, fix normals and shading.

    fmats: single material name or list (one per face); None -> default_mat.
    """
    verts = [tuple(float(c) for c in v) for v in verts]
    faces = [tuple(int(i) for i in f) for f in faces]
    origin_t = None
    if origin is not None:
        origin_t = (float(origin[0]), float(origin[1]), float(origin[2]))
        verts = [(x - origin_t[0], y - origin_t[1], z - origin_t[2]) for (x, y, z) in verts]
    if isinstance(fmats, str):
        fmats = [fmats] * len(faces)
    fmats = [default_mat if m is None else m for m in fmats]
    if len(fmats) != len(faces):
        raise ValueError(f"{name}: fmats {len(fmats)} != faces {len(faces)}")
    # sanity: no degenerate index faces, no unknown materials
    bad = set()
    for f, m in zip(faces, fmats):
        if len(set(f)) != len(f):
            bad.add(m)
        if m not in GLOBAL_MATS:
            raise ValueError(f"{name}: unknown material {m}")
    if bad:
        raise ValueError(f"{name}: degenerate faces with repeated indices")

    used = [m for m in GLOBAL_MATS if m in set(fmats)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    for m in used:
        mesh.materials.append(bpy.data.materials[m])
    slot = {m: i for i, m in enumerate(used)}
    for poly, m in zip(mesh.polygons, fmats):
        poly.material_index = slot[m]

    bm = bmesh.new()
    bm.from_mesh(mesh)
    if merge_dist > 0.0:
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=merge_dist)
    if fix_normals:
        _orient_shells_outward(bm)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.verts.index_update()
    bm.faces.index_update()
    for f in bm.faces:
        f.smooth = smooth
    extra = set()
    if extra_sharp_edges:
        for a, b in extra_sharp_edges:
            extra.add((min(a, b), max(a, b)))
    for e in bm.edges:
        if len(e.link_faces) != 2:
            e.smooth = False
            continue
        ang = e.calc_face_angle(0.0)
        mat_diff = e.link_faces[0].material_index != e.link_faces[1].material_index
        sharp = ang > math.radians(sharp_angle) or (sharp_material and mat_diff)
        if extra:
            key = (min(e.verts[0].index, e.verts[1].index), max(e.verts[0].index, e.verts[1].index))
            if key in extra:
                sharp = True
        e.smooth = not sharp
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()

    obj = bpy.data.objects.new(name, mesh)
    coll.objects.link(obj)
    if origin_t is not None:
        obj.location = origin_t
    return obj


def loft_solid(rings, band_mats=None, cap_start="fan", cap_end="fan",
               tip_start=None, tip_end=None, default_mat="Boat_Hull",
               station_mats=None, cap_mats=None):
    """Loft a sequence of closed rings (each K x 3). Returns verts, faces, fmats.

    band_mats: material name or list of K names (for the band from point j to j+1).
    station_mats: optional list of R-1 material names (one for every quad between ring i and i+1).
    cap_*: 'fan' (centroid fan), 'tip' (fan to tip_start/tip_end), 'none'.
    """
    rings = [np.asarray(r, dtype=float) for r in rings]
    K = len(rings[0])
    verts = []
    for r in rings:
        assert len(r) == K, "ring size mismatch"
        for p in r:
            verts.append((float(p[0]), float(p[1]), float(p[2])))
    if isinstance(band_mats, str) or band_mats is None:
        band_mats = [default_mat if band_mats is None else band_mats] * K
    assert len(band_mats) == K
    faces = []
    fmats = []
    R = len(rings)
    for i in range(R - 1):
        a = i * K
        b = (i + 1) * K
        if station_mats is not None:
            for j in range(K):
                j2 = (j + 1) % K
                faces.append((a + j, a + j2, b + j2, b + j))
                fmats.append(station_mats[i])
            continue
        for j in range(K):
            j2 = (j + 1) % K
            faces.append((a + j, a + j2, b + j2, b + j))
            fmats.append(band_mats[j])

    def add_cap(ring_idx, mode, tip=None, cmat=None):
        base = ring_idx * K
        pts = rings[ring_idx]
        if mode == "fan":
            c = pts.mean(axis=0)
            ci = len(verts)
            verts.append((float(c[0]), float(c[1]), float(c[2])))
            for j in range(K):
                j2 = (j + 1) % K
                faces.append((base + j, base + j2, ci))
                fmats.append(cmat if cmat else (band_mats[j] if band_mats else default_mat))
        elif mode == "tip":
            assert tip is not None
            ti = len(verts)
            verts.append((float(tip[0]), float(tip[1]), float(tip[2])))
            for j in range(K):
                j2 = (j + 1) % K
                faces.append((base + j, base + j2, ti))
                fmats.append(cmat if cmat else (band_mats[j] if band_mats else default_mat))

    if cap_start == "fan":
        add_cap(0, "fan", cmat=(cap_mats[0] if cap_mats else None))
    elif cap_start == "tip":
        add_cap(0, "tip", tip_start, cmat=(cap_mats[0] if cap_mats else None))
    if cap_end == "fan":
        add_cap(R - 1, "fan", cmat=(cap_mats[1] if cap_mats else None))
    elif cap_end == "tip":
        add_cap(R - 1, "tip", tip_end, cmat=(cap_mats[1] if cap_mats else None))
    return verts, faces, fmats


def circle_pts(r, n, phase=0.0):
    return [(r * math.cos(phase + 2 * math.pi * i / n), r * math.sin(phase + 2 * math.pi * i / n)) for i in range(n)]


def superellipse_pts(a, b, n, e=0.55, phase=0.0):
    """Closed superellipse in 2D, CCW; e<1 -> boxier, e=1 -> ellipse."""
    pts = []
    for i in range(n):
        th = phase + 2 * math.pi * i / n
        c = math.cos(th)
        s = math.sin(th)
        x = a * (abs(c) ** e) * (1 if c >= 0 else -1)
        y = b * (abs(s) ** e) * (1 if s >= 0 else -1)
        pts.append((x, y))
    return pts


def round_rect(hw, hh, r, n_corner=4):
    """Closed rounded rectangle CCW, half extents hw, hh, corner radius r."""
    r = min(r, hw * 0.999, hh * 0.999)
    pts = []
    corners = [(hw - r, hh - r, 0.0), (-(hw - r), hh - r, math.pi / 2),
               (-(hw - r), -(hh - r), math.pi), (hw - r, -(hh - r), 3 * math.pi / 2)]
    for cx, cy, a0 in corners:
        for k in range(n_corner + 1):
            a = a0 + (math.pi / 2) * k / n_corner
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def rot_pts_x(pts, ang):
    c, s = math.cos(ang), math.sin(ang)
    return [(p[0], p[1] * c - p[2] * s, p[1] * s + p[2] * c) for p in pts]


def xform(pts, matrix):
    return [tuple(matrix @ Vector(p)) for p in pts]


# ===========================================================================
# HULL PARAMETRIC DEFINITION
# ===========================================================================
Y_TRANSOM = -4.08
Y_LAST = 4.30
Y_TIP = 4.30
TIP_Z = 0.56

H_B = Curve([(-4.08, 1.190), (-3.70, 1.250), (-3.20, 1.288), (-2.60, 1.308), (-2.00, 1.310),
             (-1.40, 1.298), (-0.80, 1.265), (-0.20, 1.210), (0.40, 1.140), (1.00, 1.040),
             (1.60, 0.925), (2.20, 0.800), (2.80, 0.655), (3.30, 0.515), (3.70, 0.365),
             (4.00, 0.220), (4.12, 0.130), (4.22, 0.055), (4.30, 0.007)])
H_K = Curve([(-4.08, -0.415), (-3.60, -0.530), (-2.80, -0.630), (-1.80, -0.690), (-0.60, -0.700),
             (0.60, -0.700), (1.60, -0.655), (2.40, -0.580), (3.00, -0.480), (3.50, -0.320),
             (3.85, -0.100), (4.05, 0.050), (4.20, 0.270), (4.30, 0.470)])
H_S = Curve([(-4.08, 0.880), (-3.00, 0.850), (-2.00, 0.820), (-1.00, 0.800), (0.00, 0.790),
             (0.80, 0.780), (1.60, 0.760), (2.40, 0.730), (3.20, 0.690), (3.80, 0.640), (4.20, 0.600), (4.30, 0.600)])
H_ZC = Curve([(-4.08, -0.160), (-3.00, -0.240), (-2.00, -0.300), (-1.00, -0.340), (0.00, -0.370),
              (0.60, -0.365), (1.60, -0.320), (2.40, -0.220), (3.00, -0.100), (3.50, 0.020),
              (3.85, 0.140), (4.05, 0.260), (4.20, 0.400), (4.30, 0.520)])
H_WCR = Curve([(-4.08, 0.88), (-3.00, 0.88), (-1.50, 0.86), (0.00, 0.82), (1.00, 0.78), (2.00, 0.74),
               (2.80, 0.72), (3.50, 0.74), (4.00, 0.80), (4.30, 0.86)])
H_ZSEAM = Curve([(-4.08, 0.100), (-3.00, 0.080), (-2.00, 0.060), (-1.00, 0.050), (0.00, 0.050),
                 (1.00, 0.060), (2.00, 0.090), (3.00, 0.150), (3.50, 0.200), (4.00, 0.320), (4.20, 0.470), (4.30, 0.550)])
H_SEAMH = Curve([(-4.08, 0.075), (-3.00, 0.065), (-2.00, 0.060), (-1.00, 0.055), (0.00, 0.050),
                 (1.00, 0.045), (2.00, 0.040), (3.00, 0.032), (4.00, 0.026), (4.20, 0.020), (4.30, 0.012)])
H_CROWN = Curve([(-4.08, 0.030), (-2.00, 0.040), (-1.00, 0.048), (0.00, 0.060), (1.00, 0.065),
                 (2.00, 0.075), (3.00, 0.075), (4.00, 0.055), (4.20, 0.025), (4.30, 0.000)])
H_BULGE = Curve([(-4.08, 0.035), (-3.00, 0.045), (-2.00, 0.040), (-1.20, 0.025), (-0.40, 0.012),
                 (0.40, 0.004), (1.20, 0.000), (4.30, 0.000)])
TROUGH_DEPTH = 0.40
DECK_EDGE_DARK_Y = -0.62   # below this y the lower (below-cove) flank is dark graphite
TROUGH_T0, TROUGH_T1 = 0.36, 0.48   # cockpit tub wall in normalised half-beam t
TROUGH_Y_FULL_REAR, TROUGH_Y_FULL_FRONT = -1.10, 1.00
TROUGH_Y_ZERO_REAR, TROUGH_Y_ZERO_FRONT = -1.40, 1.38


def hull_geom(y):
    B = H_B(y)
    K = H_K(y)
    S = H_S(y)
    Zc = H_ZC(y)
    Wc = H_WCR(y) * B
    h_side = max(S - Zc, 1e-4)
    zs = H_ZSEAM(y)
    u_c = clamp((zs - Zc) / h_side, 0.10, 0.90)
    w_u = H_SEAMH(y) / h_side
    # keep cove inside side
    w_u = min(w_u, (u_c - 0.05) / 1.5, (0.95 - u_c) / 1.5)
    cove_depth = min(0.030, 0.42 * max(B - 0.004, 0.0))
    return dict(y=y, B=B, K=K, S=S, Zc=Zc, Wc=Wc, crown=H_CROWN(y), bulge=H_BULGE(y),
                u_c=u_c, w_u=w_u, z_seam=zs, seam_h=H_SEAMH(y), cove_depth=cove_depth)


def hull_bottom(y, w):
    g = hull_geom(y)
    x = g["Wc"] * w
    z = g["K"] + (g["Zc"] - g["K"]) * (w ** 1.18)
    return x, z


def hull_side(y, u):
    """Half-section (starboard, x>=0) from chine (u=0) to sheer (u=1)."""
    g = hull_geom(y)
    u = clamp(u, 0.0, 1.0)
    F = u * u * (3.0 - 2.0 * u)
    x = g["Wc"] + (g["B"] - g["Wc"]) * F + g["bulge"] * (math.sin(math.pi * u) ** 1.4)
    du = (u - g["u_c"]) / g["w_u"]
    if abs(du) < 1.5:
        cove = g["cove_depth"] * (1.0 - (du / 1.5) ** 2) ** 2
        x -= cove
    z = g["Zc"] + (g["S"] - g["Zc"]) * u
    return max(x, 0.0), z


def trough_depth(y):
    return TROUGH_DEPTH * (1.0 - smoothstep(TROUGH_Y_FULL_FRONT, TROUGH_Y_ZERO_FRONT, y)) * smoothstep(TROUGH_Y_ZERO_REAR, TROUGH_Y_FULL_REAR, y)


def trough_window(t):
    return 1.0 - smoothstep(TROUGH_T0, TROUGH_T1, abs(t))


def hull_deck(y, t):
    """Deck point at normalised half-beam t in [-1, 1]."""
    g = hull_geom(y)
    at = abs(t)
    x = g["B"] * t
    z = g["S"] + g["crown"] * ((1.0 - at * at) ** 1.3) - trough_depth(y) * trough_window(at)
    return x, z


def hull_side_frame(y, u, sign=1):
    """Point and outward frame on hull side. sign=+1 starboard, -1 port."""
    e = 1e-3
    p = Vector((sign * hull_side(y, u)[0], y, hull_side(y, u)[1]))
    py = Vector((sign * hull_side(y + e, u)[0], y + e, hull_side(y + e, u)[1]))
    pu = Vector((sign * hull_side(y, u + e)[0], y, hull_side(y, u + e)[1]))
    ty = (py - p).normalized()
    tu = (pu - p).normalized()
    n = ty.cross(tu).normalized()
    if n.x * sign < 0:
        n = -n
    return p, n, ty, tu


def hull_deck_frame(y, t):
    e = 1e-3
    p = Vector((hull_deck(y, t)[0], y, hull_deck(y, t)[1]))
    py = Vector((hull_deck(y + e, t)[0], y + e, hull_deck(y + e, t)[1]))
    pt = Vector((hull_deck(y, t + e)[0], y, hull_deck(y, t + e)[1]))
    ty = (py - p).normalized()
    tt = (pt - p).normalized()
    n = tt.cross(ty).normalized()
    if n.z < 0:
        n = -n
    return p, n, ty, tt


def hull_surface_point(y, u, sign=1, lift=0.0):
    p, n, _, _ = hull_side_frame(y, u, sign)
    return p + n * lift


# ---------------------------------------------------------------------------
# Hull builder
# ---------------------------------------------------------------------------
QUALITY = {
    "hero": dict(
        stations=64,
        side_offsets=[-2.35, -1.5, -1.12, -0.72, -0.35, 0.0, 0.35, 0.72, 1.12, 1.5, 2.35],
        side_low=2, side_high=3,
        bottom_w=[0.0, 0.10, 0.22, 0.36, 0.52, 0.68, 0.84, 1.0],
        deck_t=[0.0, 0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.43, 0.46, 0.49, 0.52,
                0.56, 0.61, 0.67, 0.74, 0.81, 0.88, 0.94, 0.975, 1.0],
    ),
    "lod1": dict(
        stations=38,
        side_offsets=[-1.5, 0.0, 1.5],
        side_low=1, side_high=2,
        bottom_w=[0.0, 0.2, 0.42, 0.65, 0.84, 1.0],
        deck_t=[0.0, 0.08, 0.16, 0.24, 0.34, 0.42, 0.48, 0.56, 0.68, 0.82, 0.93, 1.0],
    ),
}

HULL_WEIGHT = lambda y: (1.0 + 2.4 * math.exp(-((y - 4.05) / 0.55) ** 2)
                         + 1.5 * math.exp(-((y + 3.95) / 0.85) ** 2)
                         + 0.55 * math.exp(-((y - 0.0) / 1.3) ** 2)
                         + 0.35 * math.exp(-((y + 2.3) / 1.2) ** 2))


def hull_u_samples(y, q):
    g = hull_geom(y)
    u_c, w_u = g["u_c"], g["w_u"]
    offs = list(q["side_offsets"])
    us = []
    for o in offs:
        u = clamp(u_c + o * w_u, 0.02, 0.985)
        if us and u <= us[-1][0] + 1e-4:
            u = min(0.99, us[-1][0] + 1e-3)
        us.append((u, o))
    lo, hi = us[0][0], us[-1][0]
    out = []      # (u, off_for_tag); excludes u=0 (chine belongs to bottom), includes u=1 (sheer)
    nlow = q["side_low"]
    for i in range(1, nlow + 1):
        u = lo * i / (nlow + 1)
        out.append((u, (u - u_c) / w_u))
    out.extend(us)
    nhi = q["side_high"]
    for i in range(1, nhi + 1):
        u = hi + (1.0 - hi) * i / (nhi + 1)
        out.append((u, (u - u_c) / w_u))
    out.append((1.0, (1.0 - u_c) / w_u))
    clean = []
    for u, off in out:
        if not clean or u > clean[-1][0] + 1e-5:
            clean.append((u, off))
    clean[-1] = (1.0, (1.0 - u_c) / w_u)
    return clean


def hull_ring(y, q):
    """Return list of (x, z, tag) around the section; tag describes edge to next pt."""
    g = hull_geom(y)
    B = g["B"]
    ring = []
    # 1) bottom starboard, keel -> chine
    ws = q["bottom_w"]
    for i, w in enumerate(ws):
        x, z = hull_bottom(y, w)
        if i < len(ws) - 1:
            tag = ("bottom", None)
        else:
            tag = ("side", None)  # fixed below
        ring.append([x, z, tag])
    # 2) side starboard, chine -> sheer (us excludes u=0, includes u=1)
    us = hull_u_samples(y, q)
    ring[-1][2] = ("side", 0.5 * ((0.0 - g["u_c"]) / g["w_u"] + us[0][1]))
    for i, (u, off) in enumerate(us):
        x, z = hull_side(y, u)
        if i < len(us) - 1:
            tag = ("side", 0.5 * (us[i][1] + us[i + 1][1]))
        else:
            tag = ("deck", None)  # fixed below
        ring.append([x, z, tag])
    # 3) deck: from starboard sheer (t=1, already present) across to port sheer (t=-1)
    td = [t for t in reversed(q["deck_t"]) if t < 1.0 - 1e-9]   # 0.975..0.0
    full_t = td + [-t for t in q["deck_t"] if t > 1e-9]         # 0.975..0, -0.05..-1.0
    # fix first edge tag of sheer -> first deck point
    ring[-1][2] = ("deck", 0.5 * (1.0 + full_t[0]))
    for i, t in enumerate(full_t):
        x, z = hull_deck(y, t)
        if i < len(full_t) - 1:
            tag = ("deck", 0.5 * (t + full_t[i + 1]))
        else:
            tag = ("side", 0.5 * (1.0 + us[-2][1]))  # port sheer -> port side (us[-2])
        ring.append([x, z, tag])
    # 4) side port, from u just below 1 down to u=us[0][0] (exclude u=1 sheer already added)
    ups = [(u, off) for (u, off) in reversed(us[:-1])]
    for i, (u, off) in enumerate(ups):
        x, z = hull_side(y, u)
        if i < len(ups) - 1:
            tag = ("side", 0.5 * (off + ups[i + 1][1]))
        else:
            tag = ("side", 0.5 * (off + (0.0 - g["u_c"]) / g["w_u"]))
        ring.append([-x, z, tag])
    # 5) port chine
    xc, zc = hull_bottom(y, 1.0)
    ring.append([-xc, zc, ("bottom", None)])
    # 6) bottom port: w from ws[-2] down to ws[1] (exclude w=1 chine and w=0 keel=ring[0])
    rev_w = list(reversed(ws[1:-1]))  # e.g. 0.84 .. 0.10 (exclude chine w=1 and keel w=0)
    for i, w in enumerate(rev_w):
        x, z = hull_bottom(y, w)
        ring.append([-x, z, ("bottom", None)])
    return ring


def hull_material(tag, y_mid, g_mid):
    kind, val = tag
    if kind == "bottom":
        return "Boat_Dark"
    if kind == "side":
        if val is None:
            return "Boat_Hull"
        if abs(val) <= 1.5:
            return "Boat_Dark"            # recessed cove / light seam channel
        if val < -1.5:
            # dark lower flank sweeps aft diagonally from the cove down to the chine
            val_chine = (0.0 - g_mid["u_c"]) / g_mid["w_u"]
            q = clamp((val + 1.5) / max(val_chine + 1.5, 1e-3))
            y_thr = -0.62 - 1.05 * q
            if y_mid < y_thr:
                return "Boat_Dark"
        return "Boat_Hull"
    if kind == "deck":
        t = abs(val)
        if (t < 0.462 and trough_window(t) > 0.18 and trough_depth(y_mid) > 0.07):
            return "Boat_Interior"
        return "Boat_Hull"
    return "Boat_Hull"


def build_hull(coll, quality="hero"):
    q = QUALITY[quality]
    ys = sample_ys(Y_TRANSOM, Y_LAST, q["stations"], HULL_WEIGHT)
    rings = [hull_ring(y, q) for y in ys]
    K = len(rings[0])

    verts = []
    ring_idx = []
    for y, ring in zip(ys, rings):
        idx = []
        for (x, z, tag) in ring:
            idx.append(len(verts))
            verts.append((x, y, z))
        ring_idx.append(idx)
    faces = []
    fmats = []

    def mat_for(tag, y_mid):
        gm = hull_geom(y_mid)
        return hull_material(tag, y_mid, gm)

    for i in range(len(ys) - 1):
        ym = 0.5 * (ys[i] + ys[i + 1])
        ra, rb = ring_idx[i], ring_idx[i + 1]
        tags = rings[i]
        for k in range(K):
            k2 = (k + 1) % K
            faces.append((ra[k], ra[k2], rb[k2], rb[k]))
            fmats.append(mat_for(tags[k][2], ym))

    # bow tip cap: small fan at last ring (ring is tiny, stem ridge)
    ra = ring_idx[-1]
    c_bow = np.array([[verts[i][0], verts[i][1], verts[i][2]] for i in ra]).mean(axis=0)
    tip_i = len(verts)
    verts.append((float(c_bow[0]), min(float(c_bow[1]) + 0.004, 4.300), float(c_bow[2])))
    for k in range(K):
        k2 = (k + 1) % K
        faces.append((ra[k], ra[k2], tip_i))
        fmats.append(mat_for(rings[-1][k][2], ys[-1]))
    # transom cap (fan to slightly inset centre)
    tz = 0.5 * (H_S(Y_TRANSOM) + H_K(Y_TRANSOM)) + 0.03
    ci = len(verts)
    verts.append((0.0, Y_TRANSOM + 0.015, tz))
    ra = ring_idx[0]
    for k in range(K):
        k2 = (k + 1) % K
        faces.append((ra[k], ra[k2], ci))
        fmats.append(mat_for(rings[0][k][2], Y_TRANSOM))

    obj = build_object("Hull", verts, faces, fmats, coll, sharp_angle=36.0,
                       sharp_material=True, default_mat="Boat_Hull")
    return obj, dict(ys=ys, q=q, K=K)


# ===========================================================================
# CANOPY (dark teal glass bubble + graphite frame)
# ===========================================================================
C_Y = [-1.84, -1.70, -1.50, -1.25, -0.95, -0.60, -0.25, 0.15, 0.50, 0.85, 1.15, 1.38, 1.56, 1.68]
C_A = [0.110, 0.335, 0.495, 0.605, 0.670, 0.705, 0.720, 0.715, 0.685, 0.620, 0.530, 0.390, 0.200, 0.020]
C_TOP = [0.855, 0.905, 1.005, 1.075, 1.125, 1.150, 1.155, 1.145, 1.115, 1.065, 1.005, 0.935, 0.860, 0.800]
CURVE_C_A = Curve(list(zip(C_Y, C_A)))
CURVE_C_TOP = Curve(list(zip(C_Y, C_TOP)))
CANOPY_E = 0.72   # arch shape exponent (lower -> more vertical sides)
CANOPY_FRONT_TIP = (0.0, 1.725, 0.772)
CANOPY_REAR_TIP = (0.0, -1.885, 0.805)


def canopy_base_z(y):
    a = max(CURVE_C_A(y), 0.0)
    t = clamp(a / max(H_B(y), 1e-3), 0.0, 0.99)
    return hull_deck(y, t)[1] - 0.055


def canopy_arch(y, n_arch, base=None, top=None):
    """Return arch points (x, y, z) from starboard base over the top to port base, and out normals (nx, nz)."""
    a = CURVE_C_A(y)
    b = canopy_base_z(y) if base is None else base
    zt = CURVE_C_TOP(y) if top is None else top
    H = max(zt - b, 0.01)
    pts = []
    nrm = []
    for k in range(n_arch):
        phi = math.pi * k / (n_arch - 1)
        c = math.cos(phi)
        s = math.sin(phi)
        x = a * c
        z = b + H * (max(s, 0.0) ** CANOPY_E)
        pts.append((x, y, z))
    for k in range(n_arch):
        # analytic-ish normal in XZ
        if k == 0:
            nx, nz = 1.0, 0.0
        elif k == n_arch - 1:
            nx, nz = -1.0, 0.0
        else:
            k0 = max(k - 1, 0)
            k1 = min(k + 1, n_arch - 1)
            p0 = pts[k0]
            p1 = pts[k1]
            tx = p1[0] - p0[0]
            tz = p1[2] - p0[2]
            nx, nz = tz, -tx
            ln = math.hypot(nx, nz)
            if ln < 1e-9:
                nx, nz = 0.0, 1.0
            else:
                nx, nz = nx / ln, nz / ln
            if nz < 0:
                nx, nz = -nx, -nz
        nrm.append((nx, nz))
    return pts, nrm


def build_canopy(coll, quality="hero"):
    lod = (quality == "lod1")
    n_arch = 13 if lod else 25
    n_st = 18 if lod else 34
    weight = lambda y: (1.0 + 1.6 * math.exp(-((y - 1.55) / 0.28) ** 2)
                        + 1.8 * math.exp(-((y + 1.78) / 0.30) ** 2)
                        + 0.8 * math.exp(-((y + 0.4) / 0.5) ** 2))
    ys = sample_ys(-1.84, 1.68, n_st, weight)
    rings = []
    for y in ys:
        a = CURVE_C_A(y)
        b = canopy_base_z(y)
        zt = CURVE_C_TOP(y)
        H = max(zt - b, 0.01)
        pts = []
        for k in range(n_arch):
            phi = math.pi * k / (n_arch - 1)
            x = a * math.cos(phi)
            z = b + H * (max(math.sin(phi), 0.0) ** CANOPY_E)
            pts.append((x, y, z))
        # bottom closure (hidden inside hull) from port base back to starboard base
        pts.append((-0.55 * a, y, b - 0.032))
        pts.append((0.0, y, b - 0.045))
        pts.append((0.55 * a, y, b - 0.032))
        rings.append(pts)
    verts, faces, fmats = loft_solid(rings, band_mats="Boat_Glass",
                                     cap_start="tip", cap_end="tip",
                                     tip_start=CANOPY_FRONT_TIP, tip_end=CANOPY_REAR_TIP)
    glass = build_object("Canopy_Glass", verts, faces, fmats, coll, sharp_angle=50.0,
                         sharp_material=False, default_mat="Boat_Glass")

    # ---- frame: base rails + roof bows + centre spine ----
    fv, ff, fm = [], [], []

    def add_part(v, f, m):
        off = len(fv)
        fv.extend(v)
        ff.extend([tuple(i + off for i in face) for face in f])
        fm.extend(m)

    # base coaming rails
    n_rail = 16 if lod else 38
    n_prof = 8 if lod else 10
    for sign in (1, -1):
        yr = sample_ys(-1.84, 1.66, n_rail, lambda y: 1.0 + 1.5 * math.exp(-((y - 1.5) / 0.3) ** 2) + 1.6 * math.exp(-((y + 1.8) / 0.3) ** 2))
        prof = superellipse_pts(0.046, 0.028, n_prof, e=0.62)
        rrings = []
        for y in yr:
            a = CURVE_C_A(y)
            b = canopy_base_z(y)
            end_t = (1.0 - smoothstep(1.36, 1.66, y)) * smoothstep(-1.84, -1.55, y)
            sc = 0.55 + 0.45 * end_t
            cx = sign * (a + 0.012)
            cy = y
            cz = b + 0.055
            rrings.append([(cx + p[0] * sc, cy, cz + p[1] * sc) for p in prof])
        v, f, m = loft_solid(rrings, band_mats="Boat_Dark", cap_start="fan", cap_end="fan")
        add_part(v, f, m)

    # roof bows (thin graphite bands over the glass)
    def arch_ribbon(y, half_y=0.032, out=0.021, inn=0.007, cham=0.007):
        pts, nrm = canopy_arch(y, n_arch)
        sec = [(-half_y + cham, -inn), (half_y - cham, -inn), (half_y, -inn + cham), (half_y, out - cham),
               (half_y - cham, out), (-half_y + cham, out), (-half_y, out - cham), (-half_y, -inn + cham)]
        rings = []
        for (px, py, pz), (nx, nz) in zip(pts, nrm):
            ring = []
            for (sy, sn) in sec:
                ring.append((px + nx * sn, py + sy, pz + nz * sn))
            rings.append(ring)
        return loft_solid(rings, band_mats="Boat_Dark", cap_start="fan", cap_end="fan")

    for yb in ((0.30, -1.12) if lod else (0.62, -1.02)):
        v, f, m = arch_ribbon(yb)
        add_part(v, f, m)

    # centre roof spine between the bows
    n_sp = 10 if lod else 18
    sp_ofs = [0.006, -0.004, -0.010]  # z offsets: top, mid, bottom
    sp_x = [-0.034, -0.034, -0.024] if not lod else [-0.03, -0.03, -0.02]
    rings = []
    for i in range(n_sp):
        y = lerp(0.62, -1.02, i / (n_sp - 1))
        zt = CURVE_C_TOP(y)
        hw = 0.036
        ch = 0.008
        rings.append([
            (hw - ch, y, zt + 0.006), (hw, y, zt - 0.002), (hw - ch, y, zt - 0.012),
            (0.0, y, zt - 0.014), (-(hw - ch), y, zt - 0.012), (-hw, y, zt - 0.002),
            (-(hw - ch), y, zt + 0.006), (0.0, y, zt + 0.010),
        ])
    v, f, m = loft_solid(rings, band_mats="Boat_Dark", cap_start="fan", cap_end="fan")
    add_part(v, f, m)

    frame = build_object("Canopy_Frame", fv, ff, fm, coll, sharp_angle=42.0,
                         sharp_material=True, default_mat="Boat_Dark")
    return glass, frame


# ===========================================================================
# LIGHT SEAMS (flush luminous ribbons in the hull cove)
# ===========================================================================
def build_light_seams(coll, quality="hero"):
    lod = (quality == "lod1")
    n_st = 18 if lod else 56
    top_f = [-1.0, -0.72, -0.35, 0.0, 0.35, 0.72, 1.0] if not lod else [-1.0, 0.0, 1.0]
    top_l = [0.0006, 0.0028, 0.0046, 0.0054, 0.0046, 0.0028, 0.0006] if not lod else [0.0008, 0.0042, 0.0008]
    bot_f = [-0.8, 0.0, 0.8] if not lod else [-0.7, 0.0, 0.7]
    bot_l = -0.005
    y0, y1 = -0.58, 4.20
    weight = lambda y: 1.0 + 2.0 * math.exp(-((y - 4.0) / 0.6) ** 2) + 1.2 * math.exp(-((y + 0.5) / 0.3) ** 2)
    ys = sample_ys(y0, y1, n_st, weight)
    fv, ff, fm = [], [], []
    for sign in (1, -1):
        rings = []
        for y in ys:
            g = hull_geom(y)
            h_side = g["S"] - g["Zc"]
            taper = smoothstep(y0, y0 + 0.32, y) * (1.0 - smoothstep(3.50, y1, y))
            hr = max(0.0012, 0.0105 * (0.30 + 0.70 * taper))
            zc = g["z_seam"]
            u_c = (zc - g["Zc"]) / h_side
            du = hr / h_side
            ring = []
            for f, l in zip(top_f, top_l):
                u = clamp(u_c + f * du, 0.01, 0.99)
                p = hull_surface_point(y, u, sign, l)
                ring.append((p.x, p.y, p.z))
            for f in bot_f:
                u = clamp(u_c + f * du, 0.01, 0.99)
                p = hull_surface_point(y, u, sign, bot_l)
                ring.append((p.x, p.y, p.z))
            rings.append(ring)
        v, f, m = loft_solid(rings, band_mats="Boat_Emit", cap_start="fan", cap_end="fan")
        off = len(fv)
        fv.extend(v)
        ff.extend([tuple(i + off for i in face) for face in f])
        fm.extend(m)
    if not lod:
        # small flank marker dashes (mid-ship + bow shoulder)
        for sign in (1, -1):
            for (ya, yb, uc, amp) in [(0.16, 0.56, 0.700, 0.0070), (2.52, 2.74, 0.740, 0.0062)]:
                n = 11
                ysd = [lerp(ya, yb, i / (n - 1)) for i in range(n)]
                hf = lambda y, ya=ya, yb=yb, amp=amp: max(0.0012, amp * (0.22 + 0.78 * math.sin(math.pi * clamp((y - ya) / (yb - ya))) ** 0.6))
                rr = side_ribbon_rings(sign, ysd, uc, hf, [-1, -0.6, 0, 0.6, 1],
                                       [-0.0006, 0.0040, 0.0062, 0.0040, -0.0006], [-0.7, 0, 0.7], -0.004)
                v, f, m = loft_solid(rr, band_mats="Boat_Emit", cap_start="fan", cap_end="fan")
                off = len(fv)
                fv.extend(v)
                ff.extend([tuple(i + off for i in face) for face in f])
                fm.extend(m)
    return build_object("Light_Seam", fv, ff, fm, coll, sharp_angle=55.0,
                        sharp_material=False, default_mat="Boat_Emit")




# ===========================================================================
# GENERIC PART HELPERS
# ===========================================================================
from mathutils import Euler


class Parts:
    """Accumulates (verts, faces, fmats) sub-shells into one object."""

    def __init__(self):
        self.v = []
        self.f = []
        self.m = []

    def add(self, v, f, m):
        off = len(self.v)
        self.v.extend(v)
        self.f.extend([tuple(i + off for i in face) for face in f])
        self.m.extend(m)

    def add_mirrored(self, v, f, m):
        self.add(v, f, m)
        off = len(self.v)
        self.v.extend([(-x, y, z) for (x, y, z) in v])
        self.f.extend([tuple(i + off for i in reversed(face)) for face in f])
        self.m.extend(m)

    def build(self, name, coll, **kw):
        kw.setdefault("default_mat", self.m[0] if self.m else "Boat_Hull")
        return build_object(name, self.v, self.f, self.m, coll, **kw)


def superblob(center, radii, e_lat=0.62, e_lon=0.72, n_lat=8, n_lon=16, rot=(0.0, 0.0, 0.0),
              mat="Boat_Interior"):
    """Superellipsoid blob (rounded box/pillow). Returns verts, faces, fmats."""
    rx, ry, rz = radii
    Rm = rot if isinstance(rot, Matrix) else Euler(rot, "XYZ").to_matrix()
    c = Vector(center)

    def sp(val, e):
        return math.copysign(abs(val) ** e, val) if abs(val) > 1e-12 else 0.0

    verts = []
    rings = []
    for i in range(1, n_lat):
        phi = -math.pi / 2 + math.pi * i / n_lat
        cp = sp(math.cos(phi), e_lat)
        spz = sp(math.sin(phi), e_lat)
        ring = []
        for j in range(n_lon):
            th = 2 * math.pi * j / n_lon
            p = Vector((rx * cp * sp(math.cos(th), e_lon), ry * cp * sp(math.sin(th), e_lon), rz * spz))
            ring.append(c + Rm @ p)
        rings.append(ring)
    faces = []
    fm = []
    # bottom pole -> first ring
    bot_i = len(verts)
    verts.append(tuple(c + Rm @ Vector((0, 0, -rz))))
    top_i = len(verts) + 0  # placeholder; top added after rings
    ring_idx = []
    for ring in rings:
        base = len(verts)
        ring_idx.append(base)
        verts.extend([tuple(p) for p in ring])
    top_i = len(verts)
    verts.append(tuple(c + Rm @ Vector((0, 0, rz))))
    for j in range(n_lon):
        j2 = (j + 1) % n_lon
        faces.append((bot_i, ring_idx[0] + j2, ring_idx[0] + j))
        fm.append(mat)
    for i in range(len(rings) - 1):
        a, b = ring_idx[i], ring_idx[i + 1]
        for j in range(n_lon):
            j2 = (j + 1) % n_lon
            faces.append((a + j, a + j2, b + j2, b + j))
            fm.append(mat)
    a = ring_idx[-1]
    for j in range(n_lon):
        j2 = (j + 1) % n_lon
        faces.append((a + j, a + j2, top_i))
        fm.append(mat)
    return verts, faces, fm


def naca_ring(chord, t_ratio=0.12, camber=0.0, camber_pos=0.42, te_emit=False, mat="Boat_Foil"):
    """Airfoil ring: list of (chord_frac (0 at LE, 1 at TE), z_norm) closed TE->upper->LE->lower->TE.
    Returns (points[(x_frac, z)], band_mats)."""
    up_x = [1.0, 0.955, 0.86, 0.68, 0.48, 0.28, 0.12, 0.0]
    lo_x = [0.12, 0.28, 0.48, 0.68, 0.86, 0.955]

    def yt(x):
        return 5.0 * t_ratio * (0.2969 * math.sqrt(x) - 0.1260 * x - 0.3516 * x * x
                                + 0.2843 * x ** 3 - 0.1015 * x ** 4)

    def zc(x):
        if camber == 0.0:
            return 0.0
        p = camber_pos
        if x < p:
            return camber / (p * p) * (2 * p * x - x * x)
        return camber / ((1 - p) ** 2) * ((1 - 2 * p) + 2 * p * x - x * x)

    pts = []
    # TE (single point, camber line)
    pts.append((1.0, zc(1.0)))
    for x in up_x[1:]:
        pts.append((x, zc(x) + yt(x)))
    for x in lo_x:
        pts.append((x, zc(x) - yt(x)))
    n = len(pts)
    mats = [mat] * n
    if te_emit:
        mats[0] = "Boat_Emit"       # TE -> upper 0.955
        mats[n - 1] = "Boat_Emit"   # lower 0.955 -> TE
    return pts, mats


def lathe_loop(cx, cz, profile, segs, phase=0.0):
    """Revolve a closed (y, r, mat_for_next) profile loop around the Y axis at (cx, cz)."""
    rings = []
    for (y, r, _m) in profile:
        rings.append([(cx + r * math.cos(phase + 2 * math.pi * k / segs), y,
                       cz + r * math.sin(phase + 2 * math.pi * k / segs)) for k in range(segs)])
    K = segs
    R = len(profile)
    verts = []
    for ring in rings:
        verts.extend(ring)
    faces = []
    fm = []
    for i in range(R):
        a = i * K
        b = ((i + 1) % R) * K
        m = profile[i][2]
        for k in range(K):
            k2 = (k + 1) % K
            faces.append((a + k, a + k2, b + k2, b + k))
            fm.append(m)
    return verts, faces, fm


def lathe_capped(cx, cz, rings_spec, segs, tip_front=None, tip_back=None, default_mat="Boat_Thruster"):
    """Revolve open profile [(y, r, mat_next)...] around Y with fan caps / tip points."""
    rings = []
    for (y, r, _m) in rings_spec:
        rings.append([(cx + r * math.cos(2 * math.pi * k / segs), y,
                       cz + r * math.sin(2 * math.pi * k / segs)) for k in range(segs)])
    return loft_solid(rings, band_mats=[r[2] for r in rings_spec],
                      cap_start="tip" if tip_front is not None else "fan",
                      cap_end="tip" if tip_back is not None else "fan",
                      tip_start=tip_front, tip_end=tip_back, default_mat=default_mat)


def revolve_disc(origin, ax_u, ax_v, nrm, profile, segs, back_h, back_mat="Boat_Dark",
                 center_mat="Boat_Thruster"):
    """Conformal circular port. profile: [(r, h, mat_for_band_to_next)] outer -> inner."""
    o = Vector(origin)
    eu = Vector(ax_u).normalized()
    ev = Vector(ax_v).normalized()
    nn = Vector(nrm).normalized()
    rings = []
    for (r, h, _m) in profile:
        ring = []
        for k in range(segs):
            th = 2 * math.pi * k / segs
            ring.append(o + eu * (r * math.cos(th)) + ev * (r * math.sin(th)) + nn * h)
        rings.append(ring)
    K = segs
    R = len(profile)
    verts = []
    for ring in rings:
        verts.extend([tuple(p) for p in ring])
    faces = []
    fm = []
    for i in range(R - 1):
        a = i * K
        b = (i + 1) * K
        m = profile[i][2]
        for k in range(K):
            k2 = (k + 1) % K
            faces.append((a + k, a + k2, b + k2, b + k))
            fm.append(m)
    # inner centre cap
    h_last = profile[-1][1]
    ci = len(verts)
    verts.append(tuple(o + nn * (h_last + 0.002)))
    a = (R - 1) * K
    for k in range(K):
        k2 = (k + 1) % K
        faces.append((a + k, a + k2, ci))
        fm.append(center_mat)
    # back cap (embedded into hull)
    bi = len(verts)
    verts.append(tuple(o + nn * back_h))
    for k in range(K):
        k2 = (k + 1) % K
        faces.append((k, k2, bi))
        fm.append(back_mat)
    return verts, faces, fm


def side_ribbon_rings(sign, ys, u_center, half_u, top_f, top_l, bot_f, bot_l):
    rings = []
    for y in ys:
        uc = u_center(y) if callable(u_center) else u_center
        hu = half_u(y) if callable(half_u) else half_u
        ring = []
        for f, l in zip(top_f, top_l):
            u = clamp(uc + f * hu, 0.004, 0.996)
            p = hull_surface_point(y, u, sign, l)
            ring.append((p.x, p.y, p.z))
        for f in bot_f:
            u = clamp(uc + f * hu, 0.004, 0.996)
            p = hull_surface_point(y, u, sign, bot_l)
            ring.append((p.x, p.y, p.z))
        rings.append(ring)
    return rings


def deck_ribbon_rings(ys, t_center, half_t, top_f, top_l, bot_f, bot_l):
    rings = []
    for y in ys:
        tc = t_center(y) if callable(t_center) else t_center
        ht = half_t(y) if callable(half_t) else half_t
        ring = []
        for f, l in zip(top_f, top_l):
            t = clamp(tc + f * ht, -0.995, 0.995)
            p, n, _, _ = hull_deck_frame(y, t)
            p = p + n * l
            ring.append((p.x, p.y, p.z))
        for f in bot_f:
            t = clamp(tc + f * ht, -0.995, 0.995)
            p, n, _, _ = hull_deck_frame(y, t)
            p = p + n * bot_l
            ring.append((p.x, p.y, p.z))
        rings.append(ring)
    return rings


# ===========================================================================
# ENGINE COVER + REAR FINS + AERO BLADE
# ===========================================================================
EC_Y = [-4.06, -3.80, -3.40, -2.90, -2.40, -2.00, -1.78, -1.60]
EC_A = [0.30, 0.38, 0.44, 0.47, 0.47, 0.42, 0.30, 0.15]
EC_TOP = [0.915, 0.965, 1.000, 1.015, 1.000, 0.960, 0.905, 0.865]
C_EC_A = Curve(list(zip(EC_Y, EC_A)))
C_EC_TOP = Curve(list(zip(EC_Y, EC_TOP)))


def engine_cover_arch(y, n_arch=17, lift=0.0):
    a = C_EC_A(y)
    zt = C_EC_TOP(y)
    t = clamp(a / H_B(y), 0.0, 0.98)
    base = hull_deck(y, t)[1] - 0.045
    H = max(zt - base, 0.01)
    pts = []
    for k in range(n_arch):
        phi = math.pi * k / (n_arch - 1)
        x = (a + lift) * math.cos(phi)
        z = base + lift + (H + lift) * (max(math.sin(phi), 0.0) ** 0.78)
        pts.append((x, y, z))
    return pts, base


def build_engine_cover(coll, quality="hero"):
    lod = (quality == "lod1")
    n_arch = 7 if lod else 17
    n_st = 12 if lod else 30
    weight = lambda y: 1.0 + 1.2 * math.exp(-((y + 1.7) / 0.3) ** 2) + 1.0 * math.exp(-((y + 3.95) / 0.35) ** 2)
    ys = sample_ys(-4.06, -1.60, n_st, weight)
    rings = []
    for y in ys:
        pts, base = engine_cover_arch(y, n_arch)
        a = C_EC_A(y)
        pts = pts + [(-0.55 * a, y, base - 0.03), (0.0, y, base - 0.05), (0.55 * a, y, base - 0.03)]
        if y >= -4.045:
            pts = pts
        rings.append(pts)
    # ends: tiny rings; close with tips
    front_tip = (0.0, -1.56, 0.83)
    rear_tip = (0.0, -4.085, 0.90)
    v, f, m = loft_solid(rings, band_mats="Boat_Hull", cap_start="tip", cap_end="tip",
                         tip_start=front_tip, tip_end=rear_tip)
    parts = Parts()
    parts.add(v, f, m)

    # louvers / vents: dark gill slots on the cover flanks (both sides)
    n_lou = 3
    for side in (1, -1):
        for i in range(n_lou):
            yc = -2.25 - 0.26 * i
            # conformal-ish ribbon on the cover flank
            ring_sets = []
            n_s = 5 if lod else 9
            ysl = [yc - 0.085, yc - 0.03, yc + 0.03, yc + 0.085] if not lod else [yc - 0.08, yc, yc + 0.08]
            rings_l = []
            for yy in ysl:
                a = C_EC_A(yy) + 0.004
                zt = C_EC_TOP(yy)
                t = clamp(a / H_B(yy), 0.0, 0.98)
                base = hull_deck(yy, t)[1] - 0.045
                H = max(zt - base, 0.01)
                # points on arch near phi=0.62..0.9 (upper flank)
                ring = []
                for phi, lift in ((0.60, -0.02), (0.66, 0.010), (0.74, 0.014), (0.82, 0.010), (0.88, -0.02)):
                    x = side * (a + 0.002) * math.cos(phi)
                    z = base + (H + 0.002) * (math.sin(phi) ** 0.78) + lift
                    ring.append((x, yy, z))
                rings_l.append(ring)
            vv, ff, mm = loft_solid(rings_l, band_mats=["Boat_Dark"] * 5, cap_start="fan", cap_end="fan")
            parts.add(vv, ff, mm)

    # slim cyan spine on the cover top
    n_sp = 8 if lod else 20
    ysp = sample_ys(-3.70, -1.95, n_sp, lambda y: 1.0)
    sp_rings = []
    for y in ysp:
        zt = C_EC_TOP(y)
        s = 0.5 * (1.0 - math.cos(math.pi * (y + 1.95) / (-3.70 + 1.95))) if False else 1.0
        w = 0.018 * (0.35 + 0.65 * (1.0 - abs((y + 2.82) / 0.9) ** 2) ** 0.5)
        w = max(w, 0.004)
        sp_rings.append([(-w, y, zt - 0.004), (-0.6 * w, y, zt + 0.0055), (0.0, y, zt + 0.0075),
                         (0.6 * w, y, zt + 0.0055), (w, y, zt - 0.004)])
    v, f, m = loft_solid(sp_rings, band_mats=["Boat_Emit"] * 5, cap_start="fan", cap_end="fan")
    parts.add(v, f, m)
    return parts.build("Engine_Cover", coll, sharp_angle=40.0, default_mat="Boat_Hull")


def build_rear_fin(coll, side, quality="hero"):
    lod = (quality == "lod1")
    n_span = 8 if lod else 14
    root_y_le, root_y_te = -2.46, -3.26
    tip_y_le, tip_y_te = -2.98, -3.42
    root_z = 0.835
    height = 0.225
    root_x = 0.63
    tip_x = 0.71
    up_x = [0.955, 0.86, 0.68, 0.48, 0.28, 0.12, 0.0]
    lo_x = [0.12, 0.28, 0.48, 0.68, 0.86, 0.955]
    # profile: TE, upper..., LE, lower...
    prof = [(1.0, 0.0)] + [(xf, 1.0) for xf in up_x] + [(xf, -1.0) for xf in lo_x]
    rings = []
    for i in range(n_span):
        s = i / (n_span - 1)
        z = root_z - 0.035 + (height + 0.035) * s
        y_le = lerp(root_y_le, tip_y_le, s ** 0.9)
        y_te = lerp(root_y_te, tip_y_te, s ** 0.9)
        chord = y_le - y_te
        x = side * lerp(root_x, tip_x, s ** 1.2)
        t = lerp(0.076, 0.032, s)
        ring = []
        for (xf, sgn) in prof:
            yy = y_le - xf * chord
            if xf >= 1.0 or xf <= 0.0:
                th = 0.0
            else:
                th = 5.0 * t * (0.2969 * math.sqrt(xf) - 0.1260 * xf - 0.3516 * xf ** 2
                                + 0.2843 * xf ** 3 - 0.1015 * xf ** 4)
            camber = 0.018 * chord * math.sin(math.pi * min(1.0, xf * 1.1))
            xx = x + side * (camber + sgn * th)
            ring.append((xx, yy, z))
        rings.append(ring)
    K = len(rings[0])
    band_mats = ["Boat_Hull"] * K
    # ring order: 0 TE, 1..7 upper (0.955..LE), 8..13 lower (0.12..0.955)
    band_mats[6] = "Boat_Dark"      # upper 0.12 -> LE
    band_mats[7] = "Boat_Dark"      # LE -> lower 0.12
    band_mats[0] = "Boat_Emit"      # TE -> upper 0.955 : glowing trailing edge
    band_mats[K - 1] = "Boat_Emit"  # lower 0.955 -> TE
    tip_pt = (side * (tip_x + 0.012), 0.5 * (tip_y_le + tip_y_te) - 0.05, root_z + height + 0.034)
    v, f, m = loft_solid(rings, band_mats=band_mats, cap_start="fan", cap_end="tip", tip_end=tip_pt)
    parts = Parts()
    parts.add(v, f, m)
    name = "Rear_Fin_R" if side > 0 else "Rear_Fin_L"
    return parts.build(name, coll, sharp_angle=40.0, default_mat="Boat_Hull")


def build_aero_blade(coll, quality="hero"):
    """Rear aero blade / ducktail wing across the transom top."""
    lod = (quality == "lod1")
    n_span = 9 if lod else 19
    half_span = 0.98
    wing_c = Vector((0.0, -4.100, 0.975))
    prof_pts, prof_mats = naca_ring(1.0, t_ratio=0.10, camber=0.028, camber_pos=0.45, te_emit=True)
    rings = []
    for i in range(n_span):
        u = -1.0 + 2.0 * i / (n_span - 1)
        ax = abs(u)
        x = u * half_span
        chord = lerp(0.36, 0.25, ax ** 1.5)
        y_le = wing_c.y + 0.185 - 0.05 * ax ** 1.5 - 0.03 * ax
        z_c = wing_c.z + 0.075 * ax ** 2.2 - 0.012 * (1 - ax)   # upswept tips
        # slight dihedral/arch: centre lower
        ring = []
        for (xf, zn) in prof_pts:
            ring.append((x, y_le - xf * chord, z_c + zn * chord + 0.008 * (1 - ax)))
        rings.append(ring)
    v, f, m = loft_solid(rings, band_mats=prof_mats, cap_start="fan", cap_end="fan")
    parts = Parts()
    parts.add(v, f, m)
    # pylons
    for sx in (1, -1):
        px = sx * 0.40
        pv, pf, pm = superblob((px, -4.085, 0.925), (0.035, 0.10, 0.085), e_lat=0.62, e_lon=0.62,
                               n_lat=5 if lod else 8, n_lon=8 if lod else 14, rot=(math.radians(-18), 0, 0),
                               mat="Boat_Dark")
        parts.add(pv, pf, pm)
    return parts.build("Aero_Blade", coll, sharp_angle=42.0, default_mat="Boat_Hull")


# ===========================================================================
# THRUSTERS + TRANSOM TRIM
# ===========================================================================
THRUSTER_X = 0.56
THRUSTER_Z = 0.235


def build_thruster(coll, side, quality="hero"):
    """Round hydrojet nozzle: sculpted dark nacelle, titanium inner duct, glow rings, spinner + stator vanes."""
    lod = (quality == "lod1")
    cx = side * THRUSTER_X
    cz = THRUSTER_Z
    segs = 14 if lod else 36
    parts = Parts()
    # ---- nacelle + inner duct, closed profile loop (y, r, mat_for_band_to_next)
    #      flared fairing blends into the transom; thin titanium lip; wide inner duct
    prof = [
        (-3.980, 0.318, "Boat_Dark"),
        (-4.025, 0.300, "Boat_Dark"),
        (-4.070, 0.282, "Boat_Dark"),
        (-4.115, 0.270, "Boat_Dark"),
        (-4.160, 0.264, "Boat_Dark"),
        (-4.215, 0.262, "Boat_Dark"),
        (-4.262, 0.261, "Boat_Dark"),
        (-4.288, 0.256, "Boat_Thruster"),
        (-4.300, 0.245, "Boat_Thruster"),
        (-4.298, 0.233, "Boat_Thruster"),
        (-4.284, 0.225, "Boat_Thruster"),
        (-4.262, 0.220, "Boat_Thruster"),
        (-4.246, 0.215, "Boat_Thruster"),
        (-4.238, 0.207, "Boat_Emit"),
        (-4.226, 0.201, "Boat_Emit"),
        (-4.212, 0.198, "Boat_Thruster"),
        (-4.170, 0.190, "Boat_Thruster"),
        (-4.110, 0.176, "Boat_Thruster"),
        (-4.055, 0.158, "Boat_Thruster"),
        (-4.010, 0.140, "Boat_Dark"),
        (-3.980, 0.132, "Boat_Dark"),
    ]
    v, f, m = lathe_loop(cx, cz, prof, segs, phase=0.0)
    parts.add(v, f, m)

    # ---- spinner hub (pointed aft, recessed inside the nozzle; no glowing hubcap)
    hub_spec = [
        (-4.040, 0.070, "Boat_Thruster"),
        (-4.095, 0.067, "Boat_Thruster"),
        (-4.145, 0.059, "Boat_Thruster"),
        (-4.195, 0.047, "Boat_Thruster"),
        (-4.236, 0.034, "Boat_Thruster"),
        (-4.260, 0.024, "Boat_Dark"),
        (-4.272, 0.016, "Boat_Dark"),
    ]
    hub_tip = (cx, -4.286, cz)
    hub_front = (cx, -4.030, cz)
    hub_rings = [[(cx + r * math.cos(2 * math.pi * k / segs), y, cz + r * math.sin(2 * math.pi * k / segs))
                  for k in range(segs)] for (y, r, _m) in hub_spec]
    v, f, m = loft_solid(hub_rings, station_mats=[p[2] for p in hub_spec[:-1]], cap_start="tip", cap_end="tip",
                         tip_start=hub_front, tip_end=hub_tip, cap_mats=("Boat_Thruster", "Boat_Dark"))
    parts.add(v, f, m)

    # ---- stator vanes (twisted blades between hub and duct)
    n_blades = 6 if lod else 9
    for b in range(n_blades):
        th = 2 * math.pi * b / n_blades + 0.12
        rad_dir = Vector((math.cos(th), 0.0, math.sin(th)))
        tan_dir = Vector((-math.sin(th), 0.0, math.cos(th)))
        rings_b = []
        n_r = 3 if lod else 5
        for j in range(n_r):
            rr = lerp(0.060, 0.184, j / (n_r - 1))
            twist = math.radians(lerp(44.0, 24.0, j / (n_r - 1)))
            yc = -4.162 + 0.008 * (j / (n_r - 1))
            chord = lerp(0.105, 0.075, j / (n_r - 1))
            thick = 0.011
            cd = (Vector((0, 1, 0)) * math.cos(twist) + tan_dir * math.sin(twist)).normalized()
            nd = (Vector((0, 1, 0)) * (-math.sin(twist)) + tan_dir * math.cos(twist)).normalized()
            c = Vector((cx, yc, cz)) + rad_dir * rr
            ring = []
            for (cf, nf) in [(-0.5, 0.0), (-0.28, 0.5), (0.0, 0.62), (0.28, 0.5), (0.5, 0.0), (0.28, -0.5), (0.0, -0.62), (-0.28, -0.5)]:
                p = c + cd * (cf * chord) + nd * (nf * thick)
                ring.append((p.x, p.y, p.z))
            rings_b.append(ring)
        v, f, m = loft_solid(rings_b, band_mats="Boat_Thruster", cap_start="fan", cap_end="fan")
        parts.add(v, f, m)

    # keep overall length within 8.60 m (y >= -4.300)
    parts.v = [(x, y + 0.002, z) for (x, y, z) in parts.v]
    name = "Thruster_R" if side > 0 else "Thruster_L"
    return parts.build(name, coll, sharp_angle=40.0, default_mat="Boat_Thruster")


def build_transom_trim(coll, quality="hero"):
    lod = (quality == "lod1")
    parts = Parts()
    # central spine block (dark) on the transom
    n_lat, n_lon = (6, 12) if lod else (12, 24)
    v, f, m = superblob((0.0, -4.100, 0.44), (0.168, 0.038, 0.372), e_lat=0.44, e_lon=0.5,
                        n_lat=n_lat, n_lon=n_lon, mat="Boat_Dark")
    parts.add(v, f, m)
    # vertical light bar on the spine
    n_l = 8 if lod else 20
    bar_rings = []
    for i in range(n_l):
        z = lerp(0.29, 0.605, i / (n_l - 1))
        taper = 1.0 - 0.65 * (2.0 * abs((i / (n_l - 1)) - 0.5)) ** 3
        w = 0.011 * taper
        yb = -4.148 - 0.004 * (1 - taper)
        bar_rings.append([(-w, yb, z), (-0.55 * w, yb - 0.010, z), (0.0, yb - 0.013, z),
                          (0.55 * w, yb - 0.010, z), (w, yb, z), (0.6 * w, yb + 0.02, z), (-0.6 * w, yb + 0.02, z)])
    v, f, m = loft_solid(bar_rings, band_mats="Boat_Emit", cap_start="fan", cap_end="fan")
    parts.add(v, f, m)
    # silver chevron emblem above the bar
    for k, (zc, wc) in enumerate([(0.642, 0.052), (0.678, 0.038)]):
        w = 0.006 if lod else 0.018
        ch_rings = []
        for i in range(3 if lod else 9):
            t = -1.0 + 2.0 * i / (2 if lod else 8)
            x = t * wc
            z = zc + abs(t) * 0.022
            ch_rings.append([(x, -4.136, z - w), (x, -4.152, z), (x, -4.136, z + w), (x, -4.120, z)])
        v, f, m = loft_solid(ch_rings, band_mats="Boat_Hull", cap_start="fan", cap_end="fan")
        parts.add(v, f, m)
    # lower valance plate under the nozzles
    v, f, m = superblob((0.0, -4.100, -0.22), (0.74, 0.030, 0.13), e_lat=0.4, e_lon=0.45,
                        n_lat=5 if lod else 8, n_lon=8 if lod else 18, mat="Boat_Dark")
    parts.add(v, f, m)

    # upper transom brow: slim hull-coloured lip spanning the transom top
    n_b = 6 if lod else 16
    brow_rings = []
    for i in range(n_b):
        u = -1.0 + 2.0 * i / (n_b - 1)
        x = u * 0.92
        y_le = -4.045 - 0.045 * abs(u) ** 1.6
        z_c = 0.893 - 0.028 * abs(u) ** 2.2
        prof_pts = [(-0.065, -0.012), (-0.050, 0.016), (-0.015, 0.026), (0.025, 0.024), (0.060, 0.005), (0.072, -0.020), (0.0, -0.04)]
        ring = []
        for (dy, dz) in prof_pts:
            ring.append((x, y_le + dy, z_c + dz))
        brow_rings.append(ring)
    v, f, m = loft_solid(brow_rings, band_mats="Boat_Hull", cap_start="fan", cap_end="fan")
    parts.add(v, f, m)
    return parts.build("Transom_Trim", coll, sharp_angle=40.0, default_mat="Boat_Dark")




# ===========================================================================
# HYDROFOILS + HINGE MOUNTS
# ===========================================================================
FOIL_FRONT_PIVOT_R = Vector((0.62, 1.10, -0.475))
FOIL_FRONT_PIVOT_L = Vector((-0.62, 1.10, -0.475))
FOIL_REAR_PIVOT = Vector((0.0, -3.80, -0.48))


def build_front_foil(coll, side, quality="hero"):
    """Swept anhedral canard hydrofoil with upturned tiplet and glowing trailing edge."""
    lod = (quality == "lod1")
    P = FOIL_FRONT_PIVOT_R if side > 0 else FOIL_FRONT_PIVOT_L
    a = math.radians(29.0)
    S = Vector((side * math.cos(a), 0.0, -math.sin(a)))      # span direction (outboard, down)
    N = Vector((side * math.sin(a), 0.0, math.cos(a)))       # section 'up'
    L = 0.72
    Y = Vector((0.0, 1.0, 0.0))
    svals = [0.0, 0.07, 0.16, 0.27, 0.39, 0.51, 0.63, 0.74, 0.84, 0.92, 0.97, 1.0] if not lod else [0.0, 0.14, 0.32, 0.52, 0.72, 0.90, 1.0]
    n_prof = 8 if lod else 14

    def section_ring(C, le_rel, chord, t_ratio, camber, n_pts):
        prof_pts, prof_mats = naca_ring(1.0, t_ratio=t_ratio, camber=camber, camber_pos=0.42, te_emit=True)
        if n_pts < len(prof_pts):
            # subsample for LOD while keeping TE and LE
            keep = [0, 2, 4, 7, 9, 11, len(prof_pts) - 1]
            keep = sorted(set(min(k, len(prof_pts) - 1) for k in keep))
            prof_pts = [prof_pts[k] for k in keep]
            keep_mats = ["Boat_Foil"] * len(prof_pts)
            keep_mats[0] = "Boat_Emit"
            keep_mats[-1] = "Boat_Emit"
            prof_mats = keep_mats
        ring = []
        for (xf, zn) in prof_pts:
            p = C + Y * (le_rel - xf * chord) + N * (zn * chord)
            ring.append((p.x, p.y, p.z))
        return ring, prof_mats

    rings = []
    band_mats = None
    for i, s in enumerate(svals):
        C = P + S * (L * s)
        le_rel = 0.22 - 0.42 * s
        chord = 0.68 - 0.18 * s
        t_ratio = 0.125 - 0.040 * s
        camber = 0.035 - 0.012 * s
        ring, bm = section_ring(C, le_rel, chord, t_ratio, camber, n_prof)
        rings.append(ring)
        band_mats = bm
    # upturned tiplet (curving up along +N, slightly inboard)
    tip_s = [0.86, 0.97, 1.0] if not lod else [0.88, 1.0, 1.0]
    for j, t in enumerate((0.35, 0.68, 0.90, 1.0) if not lod else (0.45, 0.85, 1.0)):
        C = P + S * (L * (1.0 - 0.16 * t)) + N * (0.135 * t)
        le_rel = -0.20 - 0.025 * t
        chord = 0.50 - 0.13 * t
        t_ratio = 0.085 - 0.025 * t
        camber = 0.022 - 0.012 * t
        ring, bm = section_ring(C, le_rel, chord, t_ratio, camber, n_prof)
        rings.append(ring)
        band_mats = bm
    v, f, m = loft_solid(rings, band_mats=band_mats, cap_start="fan", cap_end="fan")
    name = "Foil_Front_R" if side > 0 else "Foil_Front_L"
    obj = build_object(name, v, f, m, coll, sharp_angle=44.0, sharp_material=True,
                       default_mat="Boat_Foil", origin=P)
    return obj


def build_rear_foil(coll, quality="hero"):
    """Central stern hydrofoil / elevator: swivel strut + swept wing + upturned tips."""
    lod = (quality == "lod1")
    P = FOIL_REAR_PIVOT
    parts = Parts()

    # ---- strut (airfoil section, chord along Y, thickness along X)
    nz = 5 if lod else 8
    strut_rings = []
    for i in range(nz):
        t = i / (nz - 1)
        z = lerp(-0.40, -0.86, t)
        y_c = lerp(-3.80, -3.84, t)
        chord = lerp(0.50, 0.34, t)
        t_ratio = lerp(0.16, 0.12, t)
        prof_pts, prof_mats = naca_ring(1.0, t_ratio=t_ratio, camber=0.0, te_emit=True)
        if lod:
            keep = [0, 2, 4, 7, 9, 11, len(prof_pts) - 1]
            prof_pts = [prof_pts[k] for k in sorted(set(keep))]
        y_le = y_c + 0.5 * chord
        ring = []
        for (xf, zn) in prof_pts:
            ring.append((zn * chord, y_le - xf * chord, z))
        strut_rings.append(ring)
    K = len(strut_rings[0])
    sbm = ["Boat_Foil"] * K
    sbm[0] = "Boat_Emit"
    sbm[K - 1] = "Boat_Emit"
    v, f, m = loft_solid(strut_rings, band_mats=sbm, cap_start="fan", cap_end="fan")
    parts.add(v, f, m)

    # ---- wing: left winglet -> wing -> right winglet
    half = 1.02
    stations = []   # (x, z, y_le, chord, t_ratio, camber)
    def wing_vals(x):
        ax = min(abs(x) / half, 1.0)
        z = -0.86 - 0.09 * (ax ** 1.6)
        y_le = -3.52 - 0.24 * (ax ** 1.25)
        chord = 0.58 - 0.17 * (ax ** 1.2)
        t_ratio = 0.115 - 0.035 * ax
        camber = 0.030 - 0.010 * ax
        return z, y_le, chord, t_ratio, camber

    def winglet(x_end, sgn, ts):
        z0, yle0, ch0, tr0, cb0 = wing_vals(x_end)
        out = []
        for t in ts:
            z = z0 + 0.19 * t
            x = x_end + sgn * (0.045 * t - 0.035 * t * t)
            y_le = yle0 - 0.02 * t
            chord = ch0 * (1.0 - 0.72 * t)
            out.append((x, z, y_le, chord, tr0 * (1.0 - 0.55 * t), cb0 * (1.0 - 0.6 * t)))
        return out

    if lod:
        xs = [0.0, 0.28, 0.55, 0.78, 0.93, half]
    else:
        xs = [0.0, 0.14, 0.30, 0.46, 0.62, 0.76, 0.87, 0.93, half]
    right_st = [(x, *wing_vals(x)) for x in xs]
    left_st = [(-x, *wing_vals(x)) for x in reversed(xs[1:-1])]
    wl_ts = (0.45, 0.85, 1.0) if lod else (0.3, 0.58, 0.82, 1.0)
    left_wl = list(reversed(winglet(-half, -1.0, wl_ts)))
    right_wl = winglet(half, 1.0, wl_ts)
    stations = left_wl + left_st + right_st + right_wl
    Y = Vector((0.0, 1.0, 0.0))
    rings = []
    band_mats = None
    for (x, z, y_le, chord, t_ratio, camber) in stations:
        prof_pts, prof_mats = naca_ring(1.0, t_ratio=t_ratio, camber=camber, camber_pos=0.42, te_emit=True)
        if lod:
            keep = [0, 2, 4, 7, 9, 11, len(prof_pts) - 1]
            prof_pts = [prof_pts[k] for k in sorted(set(keep))]
            prof_mats = ["Boat_Foil"] * len(prof_pts)
            prof_mats[0] = "Boat_Emit"
            prof_mats[-1] = "Boat_Emit"
        ring = []
        for (xf, zn) in prof_pts:
            ring.append((x, y_le - xf * chord, z + zn * chord))
        rings.append(ring)
        band_mats = prof_mats
    v, f, m = loft_solid(rings, band_mats=band_mats, cap_start="fan", cap_end="fan")
    parts.add(v, f, m)

    # ---- small cyan tip dots on winglets
    if not lod:
        for sx in (1, -1):
            z0, yle0, ch0, tr0, cb0 = wing_vals(half)
            c = Vector((sx * (half + 0.012), yle0 - 0.35 * ch0 * 0.3, z0 + 0.19))
            vv, ff, mm = superblob(c, (0.012, 0.045, 0.012), e_lat=0.8, e_lon=0.8, n_lat=5, n_lon=8, mat="Boat_Emit")
            parts.add(vv, ff, mm)
    obj = parts.build("Foil_Rear", coll, sharp_angle=44.0, default_mat="Boat_Foil", origin=P)
    return obj


def build_foil_mounts(coll, quality="hero"):
    lod = (quality == "lod1")
    parts = Parts()
    # front hinge fairings (capsule along X at the root pivot)
    for side in (1, -1):
        px = side * 0.62
        n_st = 6 if lod else 11
        n_pr = 8 if lod else 14
        rings = []
        for i in range(n_st):
            u = -1.0 + 2.0 * i / (n_st - 1)
            ax = abs(u)
            xx = px + u * 0.215
            ry = 0.030 + 0.090 * (1.0 - ax ** 2.6)
            rz = 0.020 + 0.058 * (1.0 - ax ** 2.6)
            prof = superellipse_pts(ry, rz, n_pr, e=0.72)
            rings.append([(xx, 1.10 + p[0], -0.455 + p[1]) for p in prof])
        v, f, m = loft_solid(rings, band_mats="Boat_Dark", cap_start="fan", cap_end="fan")
        parts.add(v, f, m)
        # slim cyan ring accent around the hinge pod
        if not lod:
            ring_o = []
            for i in range(14):
                a = 2 * math.pi * i / 14
                cy = 1.10 + 0.094 * math.cos(a)
                cz = -0.455 + 0.062 * math.sin(a)
                ring_o.append((px + side * 0.105, cy, cz))
            tube = []
            for i, (ax_, ay_, az_) in enumerate(ring_o):
                nxt = ring_o[(i + 1) % len(ring_o)]
                # small circular cross-section in plane orthogonal to the ring tangent; approximate with sphere-ish ring
                pass
            # simple: superblob band ring via loft of small rings along X at x=px+side*0.065
            rr = []
            for xo, sc in [(0.040, 0.5), (0.070, 1.0), (0.100, 1.0), (0.128, 0.5)]:
                prof = superellipse_pts(0.094 * sc, 0.063 * sc, 10, e=0.72)
                rr.append([(px + side * xo, 1.10 + p[0], -0.455 + p[1]) for p in prof])
            v, f, m = loft_solid(rr, band_mats="Boat_Dark", cap_start="fan", cap_end="fan")
            parts.add(v, f, m)
    # rear hinge fairing (pod under the transom)
    v, f, m = superblob((0.0, -3.815, -0.455), (0.32, 0.29, 0.092), e_lat=0.62, e_lon=0.72,
                        n_lat=6 if lod else 12, n_lon=12 if lod else 24, mat="Boat_Dark")
    parts.add(v, f, m)
    # cyan accent strip under the rear pod
    if not lod:
        v, f, m = superblob((0.0, -3.80, -0.545), (0.16, 0.014, 0.008), e_lat=0.75, e_lon=0.7, n_lat=5, n_lon=10, mat="Boat_Emit")
        parts.add(v, f, m)
    return parts.build("Foil_Mounts", coll, sharp_angle=40.0, default_mat="Boat_Dark")


# ===========================================================================
# SIDE INTAKES + ENERGY PORTS + FLANK BLADES
# ===========================================================================
INTAKE_Y0, INTAKE_Y1 = -2.62, -0.95
INTAKE_H = 0.088


def intake_u_c(y):
    s = clamp((y - INTAKE_Y0) / (INTAKE_Y1 - INTAKE_Y0))
    return 0.49 + 0.026 * (1.0 - s)


def intake_h(y):
    s = clamp((y - INTAKE_Y0) / (INTAKE_Y1 - INTAKE_Y0))
    return max(0.0014, INTAKE_H * (math.sin(math.pi * s) ** 0.66))


def build_side_intake(coll, side, quality="hero"):
    lod = (quality == "lod1")
    parts = Parts()
    y0, y1 = INTAKE_Y0, INTAKE_Y1
    wt = lambda y: 1.0 + 1.9 * math.exp(-((y - y0) / 0.22) ** 2) + 1.9 * math.exp(-((y - y1) / 0.22) ** 2)
    n_st = 8 if lod else 22
    ys = sample_ys(y0, y1, n_st, wt)
    top_f = [-1.0, -0.88, -0.72, -0.55, -0.28, 0.0, 0.28, 0.55, 0.72, 0.88, 1.0]
    top_l = [0.001, 0.019, 0.020, 0.008, 0.004, 0.003, 0.004, 0.008, 0.020, 0.019, 0.001]
    bot_f = [-0.8, 0.0, 0.8]
    bot_l = -0.008
    ring_mats = ["Boat_Hull", "Boat_Hull", "Boat_Dark", "Boat_Dark", "Boat_Dark", "Boat_Dark", "Boat_Dark",
                 "Boat_Dark", "Boat_Hull", "Boat_Hull", "Boat_Dark", "Boat_Dark", "Boat_Dark", "Boat_Dark"]
    rings = side_ribbon_rings(side, ys, intake_u_c, intake_h, top_f, top_l, bot_f, bot_l)
    v, f, m = loft_solid(rings, band_mats=ring_mats, cap_start="fan", cap_end="fan")
    parts.add(v, f, m)

    # louver vanes inside the intake
    n_v = 5 if lod else 11
    for fv in (-0.36, 0.0, 0.36):
        ys_v = sample_ys(y0 + 0.22, y1 - 0.20, n_v, lambda y: 1.0 + 1.0 * math.exp(-((y - y0) / 0.2) ** 2) + 1.0 * math.exp(-((y - y1) / 0.2) ** 2))
        uc = lambda y, fv=fv: intake_u_c(y) + fv * intake_h(y)
        hu = lambda y: max(0.004, 0.0105 * (0.4 + 0.6 * math.sin(math.pi * clamp((y - y0 - 0.2) / (y1 - y0 - 0.4))) ** 0.4))
        rr = side_ribbon_rings(side, ys_v, uc, hu, [-1, -0.6, 0, 0.6, 1], [-0.001, 0.011, 0.014, 0.011, -0.001], [-0.7, 0, 0.7], -0.005)
        v, f, m = loft_solid(rr, band_mats="Boat_Foil", cap_start="fan", cap_end="fan")
        parts.add(v, f, m)

    # cyan light strip along the upper lip
    n_c = 6 if lod else 16
    ys_c = sample_ys(y0 + 0.16, y1 - 0.14, n_c, lambda y: 1.0 + 1.2 * math.exp(-((y - y0) / 0.22) ** 2) + 1.2 * math.exp(-((y - y1) / 0.22) ** 2))
    uc = lambda y: intake_u_c(y) + 0.80 * intake_h(y)
    hu = lambda y: max(0.003, 0.0105 * (0.3 + 0.7 * math.sin(math.pi * clamp((y - y0 - 0.12) / (y1 - y0 - 0.26))) ** 0.45))
    rr = side_ribbon_rings(side, ys_c, uc, hu, [-1, -0.6, 0, 0.6, 1], [0.015, 0.023, 0.027, 0.023, 0.015], [-0.8, 0, 0.8], 0.004)
    v, f, m = loft_solid(rr, band_mats="Boat_Emit", cap_start="fan", cap_end="fan")
    parts.add(v, f, m)

    name = "Side_Intake_R" if side > 0 else "Side_Intake_L"
    return parts.build(name, coll, sharp_angle=34.0, default_mat="Boat_Dark")


PORT_Y, PORT_U = -2.42, 0.72


def build_energy_port(coll, side, quality="hero"):
    lod = (quality == "lod1")
    P, N, ty, tu = hull_side_frame(PORT_Y, PORT_U, side)
    segs = 16 if lod else 40
    R = 1.0
    profile = [
        (0.120, -0.022, "Boat_Dark"),
        (0.114, 0.006, "Boat_Dark"),
        (0.107, 0.018, "Boat_Thruster"),
        (0.095, 0.027, "Boat_Thruster"),
        (0.085, 0.026, "Boat_Dark"),
        (0.079, 0.017, "Boat_Dark"),
        (0.073, 0.020, "Boat_Emit"),
        (0.062, 0.027, "Boat_Emit"),
        (0.055, 0.027, "Boat_Thruster"),
        (0.047, 0.021, "Boat_Dark"),
        (0.036, 0.022, "Boat_Dark"),
        (0.025, 0.029, "Boat_Thruster"),
        (0.012, 0.033, "Boat_Thruster"),
    ]
    v, f, m = revolve_disc(P, ty, tu, N, profile, segs, back_h=-0.03, back_mat="Boat_Dark", center_mat="Boat_Thruster")
    parts = Parts()
    parts.add(v, f, m)
    if not lod:
        # six small radial tabs on the bezel
        for b in range(6):
            th = 2 * math.pi * b / 6 + 0.26
            rr = 0.101
            c = P + ty * (rr * math.cos(th)) + tu * (rr * math.sin(th)) + N * 0.020
            Rm = Matrix(((ty.x, tu.x, N.x), (ty.y, tu.y, N.y), (ty.z, tu.z, N.z)))
            vv, ff, mm = superblob(c, (0.012, 0.024, 0.012), e_lat=0.7, e_lon=0.7, n_lat=5, n_lon=8, rot=Rm, mat="Boat_Thruster")
            parts.add(vv, ff, mm)
    name = "Energy_Port_R" if side > 0 else "Energy_Port_L"
    return parts.build(name, coll, sharp_angle=42.0, default_mat="Boat_Thruster")


BLADE_Y = [-3.25, -2.95, -2.40, -1.50, -0.50, 0.50, 1.50, 2.50, 2.95, 3.25]
BLADE_U = [0.850, 0.868, 0.885, 0.880, 0.868, 0.855, 0.845, 0.848, 0.852, 0.850]
BLADE_H = [0.000, 0.018, 0.033, 0.040, 0.042, 0.038, 0.032, 0.025, 0.018, 0.000]
C_BLADE_U = Curve(list(zip(BLADE_Y, BLADE_U)))
C_BLADE_H = Curve(list(zip(BLADE_Y, BLADE_H)))


def build_flank_blades(coll, quality="hero"):
    lod = (quality == "lod1")
    parts = Parts()
    wt = lambda y: 1.0 + 1.2 * math.exp(-((y - 3.1) / 0.35) ** 2) + 1.2 * math.exp(-((y + 3.1) / 0.35) ** 2) + 0.5 * math.exp(-((y + 2.4) / 0.5) ** 2)
    n_st = 16 if lod else 46
    ys = sample_ys(-3.25, 3.25, n_st, wt)
    top_f = [-1.0, -0.72, -0.36, 0.0, 0.36, 0.72, 1.0]
    top_l = [0.000, 0.005, 0.012, 0.017, 0.012, 0.005, 0.000]
    bot_f = [-0.7, 0.0, 0.7]
    bot_l = -0.007
    for side in (1, -1):
        rr = side_ribbon_rings(side, ys, C_BLADE_U, lambda y: max(0.0015, C_BLADE_H(y)), top_f, top_l, bot_f, bot_l)
        v, f, m = loft_solid(rr, band_mats="Boat_Hull", cap_start="fan", cap_end="fan")
        parts.add(v, f, m)
    return parts.build("Flank_Blade", coll, sharp_angle=25.0, default_mat="Boat_Hull")


# ===========================================================================
# FOREDECK TRIM + FLOODLIGHT PODS
# ===========================================================================
def build_foredeck_trim(coll, quality="hero"):
    lod = (quality == "lod1")
    parts = Parts()

    # ---- centre spine ridge from canopy nose to bow
    n_sp = 8 if lod else 26
    ys = sample_ys(1.80, 4.06, n_sp, lambda y: 1.0 + 1.6 * math.exp(-((y - 4.02) / 0.32) ** 2) + 0.8 * math.exp(-((y - 1.82) / 0.2) ** 2))
    def half_t_sp(y):
        s = clamp((y - 1.80) / (4.06 - 1.80))
        w = 0.050 * (math.sin(math.pi * s) ** 0.55) * (1.0 - 0.35 * s)
        return max(0.0012, w / H_B(y))
    rr = deck_ribbon_rings(ys, 0.0, half_t_sp, [-1, -0.62, -0.22, 0.22, 0.62, 1], [0.0005, 0.008, 0.013, 0.013, 0.008, 0.0005], [-0.7, 0, 0.7], -0.006)
    v, f, m = loft_solid(rr, band_mats="Boat_Hull", cap_start="fan", cap_end="fan")
    parts.add(v, f, m)

    # ---- sweeping dark pinstripes on the foredeck (both sides)
    n_ps = 8 if lod else 30
    ys_p = sample_ys(1.84, 4.00, n_ps, lambda y: 1.0 + 1.8 * math.exp(-((y - 3.9) / 0.4) ** 2) + 1.0 * math.exp(-((y - 1.9) / 0.25) ** 2))
    for side in (1, -1):
        def tc(y, side=side):
            s = clamp((4.02 - y) / (4.02 - 1.84))
            return side * (0.15 + 0.50 * (s ** 1.12))
        def htc(y):
            s = clamp((4.02 - y) / (4.02 - 1.84))
            return max(0.0015, 0.0075 * (0.3 + 0.7 * math.sin(math.pi * clamp(s, 0.02, 0.98)) ** 0.4))
        rr = deck_ribbon_rings(ys_p, tc, htc, [-1, -0.5, 0, 0.5, 1], [0.0006, 0.0026, 0.0034, 0.0026, 0.0006], [-0.6, 0, 0.6], -0.003)
        v, f, m = loft_solid(rr, band_mats="Boat_Dark", cap_start="fan", cap_end="fan")
        parts.add(v, f, m)

    # ---- flush foredeck hatch (raised conformal pill) + dark seam outline
    hy0, hy1, hx = 2.24, 2.82, 0.185
    n_h = 5 if lod else 11
    hys = [lerp(hy0, hy1, i / (n_h - 1)) for i in range(n_h)]
    h_rings = []
    for y in hys:
        # rounded plan shape: half width shrinks near ends
        s = (y - hy0) / (hy1 - hy0)
        w = hx * math.sqrt(max(0.0, 1.0 - (2 * s - 1) ** 8)) if True else hx
        w = max(w, 0.004)
        t_edge = w / H_B(y)
        ring = []
        for f, l in zip([-1, -0.8, -0.45, 0, 0.45, 0.8, 1], [0.0006, 0.007, 0.0105, 0.0115, 0.0105, 0.007, 0.0006]):
            t = f * t_edge
            p, n, _, _ = hull_deck_frame(y, t)
            p = p + n * l
            ring.append((p.x, p.y, p.z))
        for f in (-0.75, 0.0, 0.75):
            t = f * t_edge
            p, n, _, _ = hull_deck_frame(y, t)
            p = p + n * (-0.006)
            ring.append((p.x, p.y, p.z))
        h_rings.append(ring)
    v, f, m = loft_solid(h_rings, band_mats="Boat_Hull", cap_start="fan", cap_end="fan")
    parts.add(v, f, m)

    # dark seam outline around the hatch (swept tube with proper in-plane offsets)
    if not lod:
        loop = []
        n_arc, n_str = 4, 4
        yy0, yy1 = hy0 + 0.004, hy1 - 0.004
        r = 0.07

        def add_seg(p0, p1, n):
            for i in range(n):
                t = i / n
                loop.append((lerp(p0[0], p1[0], t), lerp(p0[1], p1[1], t)))

        def add_arc(c, a0, a1, n):
            for i in range(n):
                a = lerp(a0, a1, i / n)
                loop.append((c[0] + r * math.sin(a), c[1] + r * math.cos(a)))

        add_seg((yy0 + r, -hx), (yy1 - r, -hx), n_str)
        add_arc((yy1 - r, -hx + r), -math.pi / 2, 0.0, n_arc)
        add_seg((yy1, -hx + r), (yy1, hx - r), n_str)
        add_arc((yy1 - r, hx - r), 0.0, math.pi / 2, n_arc)
        add_seg((yy1 - r, hx), (yy0 + r, hx), n_str)
        add_arc((yy0 + r, hx - r), math.pi / 2, math.pi, n_arc)
        add_seg((yy0, hx - r), (yy0, -hx + r), n_str)
        add_arc((yy0 + r, -hx + r), math.pi, 3 * math.pi / 2, n_arc)
        Nn = len(loop)
        rings_o = []
        for i, (yl, xl) in enumerate(loop):
            yp, xp = loop[(i - 1) % Nn]
            yn, xn = loop[(i + 1) % Nn]
            ty_, tx_ = yn - yp, xn - xp
            ln = math.hypot(ty_, tx_)
            if ln < 1e-9:
                ty_, tx_, ln = 0.0, 1.0, 1.0
            ny_, nx_ = -tx_ / ln, ty_ / ln
            ring = []
            for off, l in [(-0.0085, -0.0015), (-0.0048, 0.0032), (0.0, 0.0040), (0.0048, 0.0032),
                           (0.0085, -0.0015), (0.0048, -0.0065), (0.0, -0.0072), (-0.0048, -0.0065)]:
                yy = yl + ny_ * off
                xx = xl + nx_ * off
                t = clamp(xx / H_B(yy), -0.985, 0.985)
                p, n, _, _ = hull_deck_frame(yy, t)
                p = p + n * l
                ring.append((p.x, p.y, p.z))
            rings_o.append(ring)
        K = len(rings_o[0])
        R = len(rings_o)
        verts = []
        for r_ in rings_o:
            verts.extend(r_)
        faces = []
        fm = []
        for i in range(R):
            a = i * K
            b = ((i + 1) % R) * K
            for j in range(K):
                j2 = (j + 1) % K
                faces.append((a + j, a + j2, b + j2, b + j))
                fm.append("Boat_Dark")
        parts.add(verts, faces, fm)

    # ---- small dark tie-down lozenges near the bow shoulders
    for side in (1, -1):
        # not needed on LOD1
        if lod:
            break
        pass

    return parts.build("Foredeck_Trim", coll, sharp_angle=34.0, default_mat="Boat_Hull")


def build_floodlight_pods(coll, quality="hero"):
    """Two sleek floodlight pods recessed into the foredeck shoulders."""
    lod = (quality == "lod1")
    parts = Parts()
    ys_pod = [2.28, 2.40, 2.56, 2.72, 2.83, 2.875] if not lod else [2.30, 2.50, 2.70, 2.85]
    for side in (1, -1):
        x0 = side * 0.355
        n_pr = 8 if lod else 16
        rings = []
        for i, y in enumerate(ys_pod):
            s = i / (len(ys_pod) - 1)
            # teardrop profile: pointed tail -> full body -> blunt front
            w = 0.088 * (0.10 + 0.90 * math.sin(math.pi * min(1.0, 0.18 + 0.82 * s * 0.82)) ** 0.7) if s < 1.0 else 0.074
            w = 0.085 * (0.06 + 0.94 * math.sin(math.pi * clamp(s * 0.58 + 0.10, 0.0, 0.5)) ** 0.6)
            if s >= 0.999:
                w = 0.074
            h_top = 0.060 * (0.12 + 0.88 * math.sin(math.pi * clamp(s * 0.62 + 0.12, 0.0, 0.5)) ** 0.6)
            if s >= 0.999:
                h_top = 0.050
            t = clamp(x0 / H_B(y), -0.98, 0.98)
            zd = hull_deck(y, t)[1]
            emb = -0.030
            cz = zd + 0.5 * (h_top + emb)
            rz = 0.5 * (h_top - emb)
            prof = superellipse_pts(max(w, 0.004), rz, n_pr, e=0.72)
            rings.append([(x0 + p[0], y, cz + p[1]) for p in prof])
        rings.append(rings[-1])  # no-op guard
        rings = rings[:-1]
        v, f, m = loft_solid(rings, band_mats="Boat_Dark", cap_start="tip",
                             tip_start=(x0, 2.235, hull_deck(2.28, clamp(x0 / H_B(2.28), -0.98, 0.98))[1] + 0.018),
                             cap_end="fan")
        parts.add(v, f, m)
        # glowing lens at the front
        zd_f = hull_deck(2.86, clamp(x0 / H_B(2.86), -0.98, 0.98))[1]
        v, f, m = superblob((x0, 2.888, zd_f + 0.030), (0.050, 0.018, 0.026), e_lat=0.75, e_lon=0.75,
                            n_lat=5 if lod else 8, n_lon=8 if lod else 16, mat="Boat_Emit")
        parts.add(v, f, m)
        # dark brow / eyelid over the lens
        v, f, m = superblob((x0, 2.878, zd_f + 0.056), (0.064, 0.030, 0.016), e_lat=0.65, e_lon=0.7,
                            n_lat=5 if lod else 7, n_lon=8 if lod else 14, rot=(-0.25, 0, 0), mat="Boat_Dark")
        parts.add(v, f, m)
        # thin silver collar behind the lens
        if not lod:
            rr = []
            for yc, ww, hh in [(2.858, 0.081, 0.056), (2.870, 0.083, 0.057), (2.878, 0.078, 0.052)]:
                zd = hull_deck(yc, clamp(x0 / H_B(yc), -0.98, 0.98))[1]
                prof = superellipse_pts(ww, hh, 16, e=0.72)
                rr.append([(x0 + p[0], yc, zd + 0.032 + p[1]) for p in prof])
            v, f, m = loft_solid(rr, band_mats="Boat_Hull", cap_start="fan", cap_end="fan")
            parts.add(v, f, m)
    return parts.build("Floodlight_Pods", coll, sharp_angle=40.0, default_mat="Boat_Dark")


# ===========================================================================
# COCKPIT: seats + console
# ===========================================================================
def build_cockpit_seats(coll, quality="hero"):
    lod = (quality == "lod1")
    parts = Parts()
    nl, no = (5, 10) if lod else (8, 18)
    nl2, no2 = (4, 8) if lod else (6, 14)

    def blob(c, r, mat, rot=(0, 0, 0), lat=nl, lon=no, e_lat=0.62, e_lon=0.70):
        v, f, m = superblob(c, r, e_lat=e_lat, e_lon=e_lon, n_lat=lat, n_lon=lon, rot=rot, mat=mat)
        parts.add(v, f, m)

    for sx in (1, -1):
        x0 = sx * 0.245
        # ---- front bucket seat
        blob((x0, -0.26, 0.415), (0.225, 0.335, 0.075), "Boat_Hull", e_lat=0.55, e_lon=0.62)           # base shell
        blob((x0, -0.25, 0.525), (0.195, 0.300, 0.095), "Boat_Interior", e_lat=0.62, e_lon=0.68)        # cushion
        blob((x0 - sx * 0.165, -0.26, 0.575), (0.052, 0.270, 0.085), "Boat_Interior", e_lat=0.66, e_lon=0.66, lat=nl2, lon=no2)  # inner bolster
        blob((x0 + sx * 0.170, -0.26, 0.575), (0.052, 0.270, 0.085), "Boat_Interior", e_lat=0.66, e_lon=0.66, lat=nl2, lon=no2)  # outer bolster
        blob((x0, -0.705, 0.715), (0.215, 0.078, 0.295), "Boat_Hull", rot=(0.22, 0, 0), e_lat=0.60, e_lon=0.62)   # back shell
        blob((x0, -0.655, 0.715), (0.172, 0.064, 0.255), "Boat_Interior", rot=(0.22, 0, 0), e_lat=0.66, e_lon=0.66)  # back cushion
        blob((x0 - sx * 0.155, -0.635, 0.700), (0.044, 0.060, 0.240), "Boat_Interior", rot=(0.22, 0, 0), e_lat=0.66, e_lon=0.66, lat=nl2, lon=no2)
        blob((x0 + sx * 0.158, -0.635, 0.700), (0.044, 0.060, 0.240), "Boat_Interior", rot=(0.22, 0, 0), e_lat=0.66, e_lon=0.66, lat=nl2, lon=no2)
        blob((x0, -0.80, 0.975), (0.135, 0.064, 0.100), "Boat_Hull", rot=(0.22, 0, 0), e_lat=0.60, e_lon=0.65, lat=nl2, lon=no2)       # headrest shell
        blob((x0, -0.775, 0.975), (0.104, 0.052, 0.078), "Boat_Interior", rot=(0.22, 0, 0), e_lat=0.66, e_lon=0.68, lat=nl2, lon=no2)  # headrest pad
        # outer side accent light on the backrest shell
        blob((x0 + sx * 0.213, -0.672, 0.730), (0.012, 0.036, 0.185), "Boat_Emit", rot=(0.22, 0, 0), e_lat=0.75, e_lon=0.7, lat=nl2, lon=no2)
        # ---- rear bucket seat
        blob((x0, -1.00, 0.455), (0.205, 0.245, 0.062), "Boat_Hull", e_lat=0.55, e_lon=0.62, lat=nl2, lon=no2)
        blob((x0, -0.99, 0.540), (0.180, 0.210, 0.082), "Boat_Interior", e_lat=0.62, e_lon=0.68, lat=nl2, lon=no2)
        blob((x0, -1.315, 0.665), (0.195, 0.066, 0.225), "Boat_Hull", rot=(0.25, 0, 0), e_lat=0.60, e_lon=0.62, lat=nl2, lon=no2)
        blob((x0, -1.275, 0.665), (0.158, 0.054, 0.195), "Boat_Interior", rot=(0.25, 0, 0), e_lat=0.66, e_lon=0.66, lat=nl2, lon=no2)
        # rear outboard accent
        blob((x0 + sx * 0.193, -1.31, 0.665), (0.010, 0.030, 0.130), "Boat_Emit", rot=(0.25, 0, 0), e_lat=0.75, e_lon=0.7, lat=nl2, lon=no2)

    # ---- centre tunnel + armrest + rear bulkhead
    blob((0.0, -0.42, 0.495), (0.072, 0.52, 0.105), "Boat_Dark", e_lat=0.55, e_lon=0.60)
    blob((0.0, -0.50, 0.607), (0.060, 0.24, 0.026), "Boat_Interior", e_lat=0.7, e_lon=0.7, lat=nl2, lon=no2)
    if not lod:
        blob((0.0, -0.12, 0.604), (0.011, 0.11, 0.006), "Boat_Emit", e_lat=0.8, e_lon=0.7, lat=nl2, lon=no2)
    blob((0.0, -1.44, 0.63), (0.47, 0.062, 0.16), "Boat_Dark", e_lat=0.55, e_lon=0.6, lat=nl2, lon=no2)
    if not lod:
        blob((0.0, -1.405, 0.797), (0.30, 0.012, 0.007), "Boat_Emit", e_lat=0.8, e_lon=0.7, lat=nl2, lon=no2)
    return parts.build("Cockpit_Seats", coll, sharp_angle=50.0, default_mat="Boat_Interior")


def build_cockpit_console(coll, quality="hero"):
    lod = (quality == "lod1")
    parts = Parts()
    nl, no = (5, 10) if lod else (8, 18)
    nl2, no2 = (4, 8) if lod else (6, 14)

    def blob(c, r, mat, rot=(0, 0, 0), lat=nl, lon=no, e_lat=0.62, e_lon=0.70):
        v, f, m = superblob(c, r, e_lat=e_lat, e_lon=e_lon, n_lat=lat, n_lon=lon, rot=rot, mat=mat)
        parts.add(v, f, m)

    # dash cowl + top pad + binnacle
    blob((0.0, 0.955, 0.645), (0.445, 0.170, 0.170), "Boat_Dark", e_lat=0.52, e_lon=0.58)
    blob((0.0, 0.920, 0.805), (0.420, 0.155, 0.040), "Boat_Interior", rot=(-0.10, 0, 0), e_lat=0.62, e_lon=0.66)
    blob((-0.245, 0.860, 0.800), (0.175, 0.115, 0.072), "Boat_Dark", rot=(-0.22, 0, 0), e_lat=0.56, e_lon=0.62)
    # silver trim strip under the dash pad
    if not lod:
        blob((0.0, 0.786, 0.745), (0.400, 0.010, 0.016), "Boat_Hull", e_lat=0.7, e_lon=0.6, lat=nl2, lon=no2)
    # emissive displays (facing the driver, tilted back)
    blob((-0.245, 0.795, 0.812), (0.112, 0.012, 0.040), "Boat_Emit", rot=(0.34, 0, 0), e_lat=0.55, e_lon=0.58, lat=nl2, lon=no2)
    blob((0.095, 0.790, 0.800), (0.085, 0.012, 0.046), "Boat_Emit", rot=(0.34, 0, 0), e_lat=0.55, e_lon=0.58, lat=nl2, lon=no2)
    if not lod:
        # dark bezels around the displays
        blob((-0.245, 0.804, 0.812), (0.130, 0.012, 0.054), "Boat_Dark", rot=(0.34, 0, 0), e_lat=0.55, e_lon=0.58, lat=nl2, lon=no2)
        blob((0.095, 0.799, 0.800), (0.102, 0.012, 0.060), "Boat_Dark", rot=(0.34, 0, 0), e_lat=0.55, e_lon=0.58, lat=nl2, lon=no2)
        # re-add the emissive glass slightly proud of the bezels
        blob((-0.245, 0.791, 0.814), (0.108, 0.010, 0.038), "Boat_Emit", rot=(0.34, 0, 0), e_lat=0.55, e_lon=0.58, lat=nl2, lon=no2)
        blob((0.095, 0.786, 0.802), (0.082, 0.010, 0.044), "Boat_Emit", rot=(0.34, 0, 0), e_lat=0.55, e_lon=0.58, lat=nl2, lon=no2)
    # ambient light bar across the dash brow
    blob((0.0, 0.772, 0.838), (0.385, 0.011, 0.007), "Boat_Emit", e_lat=0.8, e_lon=0.6, lat=nl2, lon=no2)

    # steering yoke (butterfly) at driver position
    O = Vector((-0.245, 0.700, 0.715))
    Ry = Euler((0.36, 0.0, 0.0), "XYZ").to_matrix()

    def yblob(cl, radii, mat, rot_local=(0.0, 0.0, 0.0), lat=nl2, lon=no2, e_lat=0.62, e_lon=0.66):
        Rm = Ry @ Euler(rot_local, "XYZ").to_matrix()
        c = O + Ry @ Vector(cl)
        v, f, m = superblob(c, radii, e_lat=e_lat, e_lon=e_lon, n_lat=lat, n_lon=lon, rot=Rm, mat=mat)
        parts.add(v, f, m)

    yblob((0.0, 0.0, 0.0), (0.060, 0.034, 0.050), "Boat_Dark")
    yblob((-0.135, 0.0, -0.012), (0.050, 0.030, 0.075), "Boat_Dark", rot_local=(0.0, 0.22, 0.0))
    yblob((0.135, 0.0, -0.012), (0.050, 0.030, 0.075), "Boat_Dark", rot_local=(0.0, -0.22, 0.0))
    yblob((-0.078, 0.0, -0.006), (0.042, 0.022, 0.028), "Boat_Dark")
    yblob((0.078, 0.0, -0.006), (0.042, 0.022, 0.028), "Boat_Dark")
    yblob((0.0, -0.035, 0.0), (0.022, 0.007, 0.016), "Boat_Emit")
    yblob((0.0, 0.095, -0.020), (0.030, 0.110, 0.030), "Boat_Dark", e_lat=0.7, e_lon=0.75)

    # throttle lever on the centre tunnel
    blob((0.0, 0.035, 0.665), (0.026, 0.070, 0.048), "Boat_Dark", rot=(-0.40, 0, 0), e_lat=0.62, e_lon=0.66, lat=nl2, lon=no2)
    blob((0.0, -0.005, 0.712), (0.018, 0.020, 0.014), "Boat_Emit", e_lat=0.72, e_lon=0.72, lat=nl2, lon=no2)
    # small centre console switch pod between the seats
    blob((0.0, 0.20, 0.612), (0.052, 0.10, 0.030), "Boat_Dark", e_lat=0.6, e_lon=0.65, lat=nl2, lon=no2)

    return parts.build("Cockpit_Console", coll, sharp_angle=50.0, default_mat="Boat_Dark")


# ===========================================================================
# PREVIEW SCENE (not exported; previews only)
# ===========================================================================
SUN_DIR = Vector((0.64, -0.62, 0.17)).normalized()

PREVIEWS = {
    "hero_front": dict(cam=(-8.0, 9.0, 2.12), target=(0.0, 0.55, 0.52), lens=46, mode="sea"),
    "hero_rear": dict(cam=(-7.6, -8.9, 2.22), target=(0.0, -0.45, 0.52), lens=46, mode="sea"),
    "side": dict(cam=(-15.0, 0.0, 1.22), target=(0.0, 0.0, 0.50), lens=52, mode="sea"),
    "top": dict(cam=(0.0, -0.05, 17.5), target=(0.0, 0.0, 0.0), lens=36, mode="sea", top=True),
    "transom": dict(cam=(-3.5, -7.7, 1.18), target=(0.0, -3.55, 0.38), lens=58, mode="sea"),
    "foils": dict(cam=(-8.8, 2.6, 0.42), target=(0.0, -0.35, -0.32), lens=41, mode="studio"),
    "detail": dict(cam=(-3.05, 3.15, 2.55), target=(0.03, 0.05, 0.60), lens=48, mode="sea"),
    "lod1": dict(cam=(-8.0, 9.0, 2.12), target=(0.0, 0.55, 0.52), lens=46, mode="sea", asset="lod1"),
}


def look_at(obj, target):
    d = Vector(target) - obj.location
    obj.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()


def _sky_world(name, studio=False):
    w = bpy.data.worlds.new(name)
    w.use_nodes = True
    nt = w.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    nt.links.new(bg.outputs[0], out.inputs[0])
    tc = nt.nodes.new("ShaderNodeTexCoord")
    nrm = nt.nodes.new("ShaderNodeVectorMath")
    nrm.operation = "NORMALIZE"
    nt.links.new(tc.outputs["Generated"], nrm.inputs[0])
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(nrm.outputs["Vector"], sep.inputs[0])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    nt.links.new(sep.outputs["Z"], ramp.inputs["Factor"])
    cr = ramp.color_ramp
    cr.interpolation = "EASE"
    if studio:
        stops = [(-0.4, "#021318"), (0.0, "#083039"), (0.07, "#0F4650"), (0.18, "#0B3640"), (0.45, "#072831"), (1.0, "#03161C")]
        strength = 0.55
    else:
        stops = [(-0.2, "#E9C7A2"), (0.0, "#FFDDB2"), (0.025, "#F8D8B6"), (0.06, "#C9E0DA"),
                 (0.11, "#8ACBD6"), (0.19, "#5DB4CE"), (0.34, "#3F96B8"), (0.6, "#2F7C9F"), (1.0, "#236387")]
        strength = 0.66
    els = cr.elements
    while len(els) > 1:
        els.remove(els[-1])
    els[0].position = clamp(stops[0][0])
    els[0].color = (*srgb_hex(stops[0][1]), 1.0)
    for pos, hx in stops[1:]:
        el = els.new(clamp(pos))
        el.color = (*srgb_hex(hx), 1.0)
    # sun glow
    dot = nt.nodes.new("ShaderNodeVectorMath")
    dot.operation = "DOT_PRODUCT"
    nt.links.new(nrm.outputs["Vector"], dot.inputs[0])
    dot.inputs[1].default_value = SUN_DIR
    mx = nt.nodes.new("ShaderNodeMath")
    mx.operation = "MAXIMUM"
    nt.links.new(dot.outputs["Value"], mx.inputs[0])
    mx.inputs[1].default_value = 0.0
    pw1 = nt.nodes.new("ShaderNodeMath")
    pw1.operation = "POWER"
    nt.links.new(mx.outputs[0], pw1.inputs[0])
    pw1.inputs[1].default_value = 180.0
    pw2 = nt.nodes.new("ShaderNodeMath")
    pw2.operation = "POWER"
    nt.links.new(mx.outputs[0], pw2.inputs[0])
    pw2.inputs[1].default_value = 7.0
    mul1 = nt.nodes.new("ShaderNodeMath")
    mul1.operation = "MULTIPLY"
    nt.links.new(pw1.outputs[0], mul1.inputs[0])
    mul1.inputs[1].default_value = 22.0 if not studio else 10.0
    mul2 = nt.nodes.new("ShaderNodeMath")
    mul2.operation = "MULTIPLY"
    nt.links.new(pw2.outputs[0], mul2.inputs[0])
    mul2.inputs[1].default_value = 0.55
    addm = nt.nodes.new("ShaderNodeMath")
    addm.operation = "ADD"
    nt.links.new(mul1.outputs[0], addm.inputs[0])
    nt.links.new(mul2.outputs[0], addm.inputs[1])
    glow_col = nt.nodes.new("ShaderNodeMixRGB") if hasattr(bpy.types, "ShaderNodeMixRGB") else None
    # use vector math: ramp color + glow * warm
    warm = nt.nodes.new("ShaderNodeVectorMath")
    warm.operation = "SCALE"
    glow_vec = (1.0, 0.72, 0.42) if not studio else (0.9, 0.72, 0.5)
    warm.inputs[0].default_value = glow_vec
    nt.links.new(addm.outputs[0], warm.inputs["Scale"])
    addv = nt.nodes.new("ShaderNodeVectorMath")
    addv.operation = "ADD"
    nt.links.new(ramp.outputs["Color"], addv.inputs[0])
    nt.links.new(warm.outputs["Vector"], addv.inputs[1])
    nt.links.new(addv.outputs["Vector"], bg.inputs["Color"])
    bg.inputs["Strength"].default_value = strength
    return w


def _make_water_material():
    mat = bpy.data.materials.new("PREVIEW_Water")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (0.55, 0.55, 0.55)
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    n1 = nt.nodes.new("ShaderNodeTexNoise")
    n1.inputs["Scale"].default_value = 3.4
    n1.inputs["Detail"].default_value = 7.0
    n1.inputs["Roughness"].default_value = 0.62
    n1.inputs["Distortion"].default_value = 0.55
    nt.links.new(mp.outputs["Vector"], n1.inputs["Vector"])
    n2 = nt.nodes.new("ShaderNodeTexNoise")
    n2.inputs["Scale"].default_value = 0.55
    n2.inputs["Detail"].default_value = 3.0
    n2.inputs["Roughness"].default_value = 0.55
    nt.links.new(mp.outputs["Vector"], n2.inputs["Vector"])
    mixn = nt.nodes.new("ShaderNodeMixRGB")
    mixn.blend_type = "ADD"
    mixn.inputs["Fac"].default_value = 0.4
    nt.links.new(n1.outputs["Factor"], mixn.inputs["Color1"])
    nt.links.new(n2.outputs["Factor"], mixn.inputs["Color2"])
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.32
    bump.inputs["Distance"].default_value = 0.22
    nt.links.new(mixn.outputs["Color"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    nt.links.new(n2.outputs["Factor"], ramp.inputs["Factor"])
    ramp.color_ramp.elements[0].position = 0.35
    ramp.color_ramp.elements[0].color = (*srgb_hex("#06343C"), 1.0)
    ramp.color_ramp.elements[1].position = 0.75
    ramp.color_ramp.elements[1].color = (*srgb_hex("#0F6C74"), 1.0)
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.065
    bsdf.inputs["IOR"].default_value = 1.333
    bsdf.inputs["Metallic"].default_value = 0.0
    return mat


def _make_studio_floor_material():
    mat = bpy.data.materials.new("PREVIEW_StudioFloor")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*srgb_hex("#04191F"), 1.0)
    bsdf.inputs["Roughness"].default_value = 0.58
    bsdf.inputs["Metallic"].default_value = 0.05
    return mat


def build_preview_scene(hero_coll=None, lod_coll=None):
    """Add lights, cameras, water/studio floor and world(s) under a PREVIEW collection."""
    scene = bpy.context.scene
    prev = bpy.data.collections.new("PREVIEW")
    scene.collection.children.link(prev)
    # water plane
    bpy.ops.mesh.primitive_plane_add(size=600, location=(0, 0, 0))
    water = bpy.context.object
    water.name = "PREVIEW_Water"
    for c in list(water.users_collection):
        c.objects.unlink(water)
    prev.objects.link(water)
    water.data.materials.append(_make_water_material())
    # studio floor
    bpy.ops.mesh.primitive_plane_add(size=80, location=(0, 0, -1.38))
    floor = bpy.context.object
    floor.name = "PREVIEW_StudioFloor"
    for c in list(floor.users_collection):
        c.objects.unlink(floor)
    prev.objects.link(floor)
    floor.data.materials.append(_make_studio_floor_material())
    floor.hide_render = True
    water.hide_render = False

    # sun
    sun_data = bpy.data.lights.new("PREVIEW_Sun", type="SUN")
    sun_data.energy = 3.2
    sun_data.angle = math.radians(2.5)
    sun_data.color = (1.0, 0.82, 0.62)
    sun = bpy.data.objects.new("PREVIEW_Sun", sun_data)
    prev.objects.link(sun)
    sun.rotation_euler = SUN_DIR.to_track_quat("Z", "Y").to_euler()

    def area(name, loc, energy, size, color, target=(0.0, 0.0, 0.4)):
        ld = bpy.data.lights.new(name, type="AREA")
        ld.energy = energy
        ld.size = size
        ld.color = color
        ob = bpy.data.objects.new(name, ld)
        prev.objects.link(ob)
        ob.location = loc
        look_at(ob, target)
        return ob

    area("PREVIEW_KeyA", (-6.0, 4.5, 6.2), 1100, 6.0, (1.0, 0.90, 0.78))
    area("PREVIEW_KeyB", (6.5, 5.5, 5.0), 700, 5.0, (0.86, 0.93, 1.0))
    area("PREVIEW_RearFill", (1.0, -9.5, 5.5), 900, 6.0, (0.82, 0.93, 1.0))
    studio_lights = [
        area("PREVIEW_StudioKey", (-8.0, 3.0, 1.5), 520, 4.5, (1.0, 0.92, 0.82), target=(0.0, -0.5, -0.15)),
        area("PREVIEW_StudioRim", (4.0, -7.5, 2.2), 900, 3.5, (0.72, 0.90, 1.0), target=(0.0, -1.6, 0.0)),
        area("PREVIEW_StudioFill", (2.0, 6.0, 1.0), 260, 4.0, (0.80, 0.92, 1.0), target=(0.0, 0.4, -0.2)),
    ]
    for l in studio_lights:
        l.hide_render = True

    # cameras
    cams = {}
    for name, cfg in PREVIEWS.items():
        cd = bpy.data.cameras.new("PREVIEW_Cam_" + name)
        cd.lens = cfg["lens"]
        cd.sensor_width = 36.0
        cd.clip_start = 0.05
        cd.clip_end = 800.0
        ob = bpy.data.objects.new("PREVIEW_Cam_" + name, cd)
        prev.objects.link(ob)
        ob.location = cfg["cam"]
        if cfg.get("top"):
            ob.rotation_euler = (0.0, 0.0, 0.0)
        else:
            look_at(ob, cfg["target"])
        cams[name] = ob

    worlds = {"sea": _sky_world("PREVIEW_World_Sea", studio=False),
              "studio": _sky_world("PREVIEW_World_Studio", studio=True)}
    return dict(prev=prev, water=water, floor=floor, cams=cams, worlds=worlds,
                hero_coll=hero_coll, lod_coll=lod_coll, studio_lights=studio_lights,
                lights=[sun] + [o for o in prev.objects if o.type == "LIGHT" and o.name != "PREVIEW_Sun"])


def render_preview(name, ctx, outdir, res=(1600, 900), samples=128, engine="CYCLES", cpu=False, post=True):
    scene = bpy.context.scene
    cfg = PREVIEWS[name]
    scene.camera = ctx["cams"][name]
    mode = cfg["mode"]
    ctx["water"].hide_render = (mode != "sea")
    ctx["floor"].hide_render = (mode != "studio")
    scene.world = ctx["worlds"][mode]
    for l in ctx.get("studio_lights", []):
        l.hide_render = (mode != "studio")
    asset = cfg.get("asset", "hero")
    if ctx.get("hero_coll") is not None:
        ctx["hero_coll"].hide_render = (asset != "hero")
    if ctx.get("lod_coll") is not None:
        ctx["lod_coll"].hide_render = (asset != "lod1")
    r = scene.render
    r.resolution_x, r.resolution_y = res
    r.resolution_percentage = 100
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGB"
    r.image_settings.color_depth = "8"
    r.film_transparent = False
    if engine.upper() == "CYCLES":
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU" if cpu else "GPU"
        scene.cycles.samples = samples
        scene.cycles.use_denoising = True
        try:
            scene.cycles.denoiser = "OPENIMAGEDENOISE"
        except Exception:
            pass
        scene.cycles.max_bounces = 8
        scene.cycles.glossy_bounces = 6
        scene.cycles.transmission_bounces = 8
        scene.cycles.transparent_max_bounces = 12
        scene.cycles.caustics_reflective = False
        scene.cycles.caustics_refractive = False
        scene.cycles.use_adaptive_sampling = True
        scene.cycles.adaptive_threshold = 0.03
    else:
        scene.render.engine = "BLENDER_EEVEE"
    try:
        scene.view_settings.view_transform = "AgX"
        scene.view_settings.look = "AgX - Medium High Contrast"
    except Exception:
        pass
    scene.view_settings.exposure = 0.0
    os.makedirs(outdir, exist_ok=True)
    raw_path = os.path.join(outdir, f"boat_{name}.png")
    r.filepath = raw_path
    t0 = time.time()
    bpy.ops.render.render(write_still=True)
    if post:
        post_process(raw_path, raw_path)
    print(f"[render] {name}: {time.time() - t0:.1f}s -> {raw_path}")
    return raw_path


# ===========================================================================
# MAIN / CLI
# ===========================================================================
def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--draft", action="store_true")
    ap.add_argument("--previews", default="all")
    ap.add_argument("--samples", type=int, default=96)
    ap.add_argument("--res", default="1600x900")
    ap.add_argument("--engine", default="cycles")
    ap.add_argument("--cpu", action="store_true")
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--no-export", action="store_true")
    ap.add_argument("--no-save", action="store_true")
    ap.add_argument("--no-post", action="store_true")
    return ap.parse_args(argv)


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    return scene


# ===========================================================================
# VALIDATION / EXPORT / SAVE / POST
# ===========================================================================
FOIL_PIVOTS = {
    "Foil_Front_L": FOIL_FRONT_PIVOT_L,
    "Foil_Front_R": FOIL_FRONT_PIVOT_R,
    "Foil_Rear": FOIL_REAR_PIVOT,
}

EXPECTED_NODES = [
    "Hull", "Canopy_Glass", "Canopy_Frame", "Cockpit_Seats", "Cockpit_Console",
    "Thruster_L", "Thruster_R", "Transom_Trim", "Engine_Cover", "Rear_Fin_L", "Rear_Fin_R",
    "Aero_Blade", "Side_Intake_L", "Side_Intake_R", "Energy_Port_L", "Energy_Port_R",
    "Flank_Blade", "Foredeck_Trim", "Floodlight_Pods", "Light_Seam", "Foil_Mounts",
    "Foil_Front_L", "Foil_Front_R", "Foil_Rear",
]

HERO_TRI_RANGE = (50000, 70000)
LOD1_TRI_RANGE = (15000, 20000)


def validate_set(coll, label, tri_range):
    """Watertightness / manifold / duplicate / normal / budget validation for one asset set."""
    objs = sorted(coll.objects, key=lambda o: o.name)
    rep = {"asset": label, "objects": [], "totals": {}, "issues": []}
    bb_min = [1e9, 1e9, 1e9]
    bb_max = [-1e9, -1e9, -1e9]
    tot_tris = 0
    tot_verts = 0
    tot_faces = 0
    tot_shells = 0
    mats_all = set()
    for ob in objs:
        me = ob.data
        bm = bmesh.new()
        bm.from_mesh(me)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        tris = sum(len(f.verts) - 2 for f in bm.faces)
        nonman = boundary = wire = zero_area = 0
        for e in bm.edges:
            n = len(e.link_faces)
            if n == 0:
                wire += 1
            elif n == 1:
                boundary += 1
            elif n > 2:
                nonman += 1
        for f in bm.faces:
            if f.calc_area() < 1e-9:
                zero_area += 1
        seen = set()
        dup = 0
        for f in bm.faces:
            key = tuple(sorted((round(v.co.x, 4), round(v.co.y, 4), round(v.co.z, 4)) for v in f.verts))
            if key in seen:
                dup += 1
            seen.add(key)
        visited = set()
        neg = zero_vol = shells = 0
        min_vol = 1e9
        for f in bm.faces:
            if f.index in visited:
                continue
            stack = [f]
            visited.add(f.index)
            comp = []
            while stack:
                cf = stack.pop()
                comp.append(cf)
                for e in cf.edges:
                    for nf in e.link_faces:
                        if nf.index not in visited:
                            visited.add(nf.index)
                            stack.append(nf)
            shells += 1
            vol = 0.0
            for cf in comp:
                vs = [v.co for v in cf.verts]
                for i in range(1, len(vs) - 1):
                    vol += vs[0].dot(vs[i].cross(vs[i + 1])) / 6.0
            min_vol = min(min_vol, vol)
            if vol < -1e-7:
                neg += 1
            elif vol < 1e-6:
                zero_vol += 1
        loose = sum(1 for v in bm.verts if not v.link_edges)
        bm.free()
        mats = [m.name for m in me.materials]
        bad_mats = [m for m in mats if m not in GLOBAL_MATS]
        mats_all.update(mats)
        ox, oy, oz = ob.location
        xs = [v.co.x + ox for v in me.vertices]
        ys = [v.co.y + oy for v in me.vertices]
        zs = [v.co.z + oz for v in me.vertices]
        b = [round(min(xs), 4), round(min(ys), 4), round(min(zs), 4),
             round(max(xs), 4), round(max(ys), 4), round(max(zs), 4)]
        for i in range(3):
            bb_min[i] = min(bb_min[i], b[i])
            bb_max[i] = max(bb_max[i], b[3 + i])
        loc = [round(float(v), 5) + 0.0 for v in ob.location]
        rot = [round(float(v), 5) + 0.0 for v in ob.rotation_euler]
        scl = [round(float(v), 5) + 0.0 for v in ob.scale]
        entry = dict(name=ob.name, tris=tris, verts=len(me.vertices), faces=len(me.polygons),
                     materials=mats, non_manifold_edges=nonman, boundary_edges=boundary,
                     wire_edges=wire, zero_area_faces=zero_area, duplicate_faces=dup,
                     loose_verts=loose, shells=shells, inverted_shells=neg,
                     negligible_volume_shells=zero_vol, min_shell_volume=round(min_vol, 9),
                     location_blender=loc, rotation=rot, scale=scl, bbox_blender=b)
        rep["objects"].append(entry)
        tot_tris += tris
        tot_verts += len(me.vertices)
        tot_faces += len(me.polygons)
        tot_shells += shells
        if nonman or boundary or wire:
            rep["issues"].append(f"{ob.name}: non-manifold={nonman} boundary={boundary} wire={wire}")
        if zero_area:
            rep["issues"].append(f"{ob.name}: {zero_area} zero-area faces")
        if dup:
            rep["issues"].append(f"{ob.name}: {dup} duplicate faces")
        if loose:
            rep["issues"].append(f"{ob.name}: {loose} loose vertices")
        if neg or zero_vol:
            rep["issues"].append(f"{ob.name}: {neg} inverted / {zero_vol} negligible-volume shells")
        if bad_mats:
            rep["issues"].append(f"{ob.name}: invalid materials {bad_mats}")
        if ob.name in FOIL_PIVOTS:
            exp = FOIL_PIVOTS[ob.name]
            if (Vector(ob.location) - exp).length > 1e-5:
                rep["issues"].append(f"{ob.name}: pivot {tuple(ob.location)} != expected {tuple(exp)}")
            if any(abs(v) > 1e-6 for v in rot) or any(abs(v - 1.0) > 1e-6 for v in scl):
                rep["issues"].append(f"{ob.name}: non-identity rotation/scale {rot} / {scl}")
    names = [o.name for o in objs]
    for n in EXPECTED_NODES:
        if n not in names:
            rep["issues"].append(f"missing expected node: {n}")
    dims = [round(bb_max[i] - bb_min[i], 4) for i in range(3)]
    if not (tri_range[0] <= tot_tris <= tri_range[1]):
        rep["issues"].append(f"triangle budget {tot_tris} outside {tri_range[0]}..{tri_range[1]}")
    rep["totals"] = dict(objects=len(objs), triangles=tot_tris, vertices=tot_verts, faces=tot_faces,
                         shells=tot_shells, triangle_budget=list(tri_range),
                         materials_used=sorted(mats_all),
                         bbox_min=bb_min, bbox_max=bb_max, dimensions_xyz=dims)
    return rep


def export_glb(path, coll):
    objs = list(coll.objects)
    for ob in bpy.data.objects:
        try:
            ob.select_set(False)
        except Exception:
            pass
    for ob in objs:
        ob.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    kwargs = dict(
        filepath=str(path), export_format="GLB", use_selection=True, export_apply=True,
        export_yup=True, export_texcoords=False, export_normals=True, export_tangents=False,
        export_materials="EXPORT", export_cameras=False, export_lights=False,
        export_animations=False, export_extras=False, export_skins=False,
        export_morph=False, export_attributes=False, export_vertex_color="NONE",
        export_import_convert_lighting_mode="SPEC",
    )
    supported = set(p.identifier for p in bpy.ops.export_scene.gltf.get_rna_type().properties)
    kwargs = {k: v for k, v in kwargs.items() if k in supported}
    bpy.ops.export_scene.gltf(**kwargs)
    size = os.path.getsize(path) / 1024.0
    print(f"[export] {path} ({size:.0f} KiB, {len(objs)} objects)")


def rename_coll(coll, prefix):
    for ob in list(coll.objects):
        if ob.data is not None:
            ob.data.name = prefix + ob.data.name
        ob.name = prefix + ob.name


def unrename_coll(coll, prefix):
    for ob in list(coll.objects):
        if ob.name.startswith(prefix):
            ob.name = ob.name[len(prefix):]
        if ob.data is not None and ob.data.name.startswith(prefix):
            ob.data.name = ob.data.name[len(prefix):]


POST_SCRIPT = r"""
import sys
import numpy as np
from PIL import Image, ImageFilter
src, dst = sys.argv[1], sys.argv[2]
im = Image.open(src).convert("RGB")
a = np.asarray(im).astype(np.float32) / 255.0
lum = a.max(axis=2)
mask = np.clip((lum - 0.80) / 0.20, 0.0, 1.0) ** 1.6
mb = Image.fromarray((np.clip(a * mask[..., None], 0, 1) * 255).astype(np.uint8))
b1 = np.asarray(mb.filter(ImageFilter.GaussianBlur(6))).astype(np.float32) / 255.0
b2 = np.asarray(mb.filter(ImageFilter.GaussianBlur(24))).astype(np.float32) / 255.0
halo = 0.55 * b1 + 0.70 * b2
halo = halo * np.array([0.70, 0.92, 1.0], dtype=np.float32)
out = 1.0 - (1.0 - a) * (1.0 - np.clip(halo, 0.0, 1.0) * 0.60)
h, w = out.shape[:2]
yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
r = np.sqrt(((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2) / 1.4142
vig = 1.0 - 0.13 * np.clip(r, 0.0, 1.0) ** 2.2
out = np.clip(out * vig[..., None], 0.0, 1.0)
Image.fromarray((out * 255 + 0.5).astype(np.uint8)).save(dst, optimize=True)
"""


def post_process(path, out_path):
    try:
        r = subprocess.run([PYTHON_BIN, "-c", POST_SCRIPT, str(path), str(out_path)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            print("[post] failed:", r.stderr[-400:])
    except Exception as e:
        print("[post] error:", e)


# ===========================================================================
# BUILD / MAIN
# ===========================================================================
def build_set(coll, q):
    d = {}
    d["hull"], d["hull_info"] = build_hull(coll, q)
    d["glass"], d["frame"] = build_canopy(coll, q)
    d["seam"] = build_light_seams(coll, q)
    d["seats"] = build_cockpit_seats(coll, q)
    d["console"] = build_cockpit_console(coll, q)
    d["thruster_l"] = build_thruster(coll, -1, q)
    d["thruster_r"] = build_thruster(coll, 1, q)
    d["transom"] = build_transom_trim(coll, q)
    d["engine"] = build_engine_cover(coll, q)
    d["fin_l"] = build_rear_fin(coll, -1, q)
    d["fin_r"] = build_rear_fin(coll, 1, q)
    d["aero"] = build_aero_blade(coll, q)
    d["intake_l"] = build_side_intake(coll, -1, q)
    d["intake_r"] = build_side_intake(coll, 1, q)
    d["port_l"] = build_energy_port(coll, -1, q)
    d["port_r"] = build_energy_port(coll, 1, q)
    d["blade"] = build_flank_blades(coll, q)
    d["foredeck"] = build_foredeck_trim(coll, q)
    d["pods"] = build_floodlight_pods(coll, q)
    d["mounts"] = build_foil_mounts(coll, q)
    d["foil_fl"] = build_front_foil(coll, -1, q)
    d["foil_fr"] = build_front_foil(coll, 1, q)
    d["foil_r"] = build_rear_foil(coll, q)
    return d


def print_validation(rep):
    t = rep["totals"]
    print("=" * 72)
    print(f"[validate] {rep['asset']}: {t['objects']} objects, {t['triangles']} tris, "
          f"{t['vertices']} verts, {t['shells']} closed shells")
    print(f"[validate] materials: {', '.join(t['materials_used'])}")
    print(f"[validate] bbox min {t['bbox_min']} max {t['bbox_max']} dims {t['dimensions_xyz']}")
    if rep["issues"]:
        print(f"[validate] ISSUES ({len(rep['issues'])}):")
        for i in rep["issues"]:
            print("   -", i)
    else:
        print("[validate] OK: manifold, watertight, no duplicate/degenerate faces, outward normals, budgets met")
    print("=" * 72)


def main():
    args = parse_args()
    t_start = time.time()
    draft = args.draft
    if draft:
        args.no_export = True
        args.no_save = True
    scene = reset_scene()
    create_materials()
    hero_coll = bpy.data.collections.new("NACRE7_Hero")
    scene.collection.children.link(hero_coll)
    lod_coll = bpy.data.collections.new("NACRE7_LOD1")
    scene.collection.children.link(lod_coll)

    # ---------------- hero ----------------
    build_set(hero_coll, "hero")
    rep_hero = validate_set(hero_coll, "boat.glb (hero)", HERO_TRI_RANGE)
    print_validation(rep_hero)
    ASSETS_MODELS.mkdir(parents=True, exist_ok=True)
    if not args.no_export:
        export_glb(ASSETS_MODELS / "boat.glb", hero_coll)

    # ---------------- LOD1 (clean node names at export) ----------------
    rename_coll(hero_coll, "HERO_")
    build_set(lod_coll, "lod1")
    rep_lod = validate_set(lod_coll, "boat_lod1.glb (LOD1)", LOD1_TRI_RANGE)
    print_validation(rep_lod)
    if not args.no_export:
        export_glb(ASSETS_MODELS / "boat_lod1.glb", lod_coll)
    rename_coll(lod_coll, "LOD1_")
    unrename_coll(hero_coll, "HERO_")

    # ---------------- report ----------------
    foil_report = {}
    for name, piv in FOIL_PIVOTS.items():
        foil_report[name] = dict(
            pivot_blender_xyz=[round(float(v), 4) for v in piv],
            pivot_godot_xyz=[round(float(piv.x), 4), round(float(piv.z), 4), round(-float(piv.y), 4)],
            local_axes="identity in rest pose; rotate around local X (positive = trailing edge down)",
            parent="scene root (direct child of imported boat root)",
        )
    report = dict(generated=time.strftime("%Y-%m-%d %H:%M:%S"), hero=rep_hero, lod1=rep_lod,
                  foil_nodes=foil_report,
                  material_interface=GLOBAL_MATS,
                  coordinates=dict(blender="+Y bow, +X starboard, +Z up; origin waterline amidships",
                                   godot="+Z aft, +X starboard, +Y up; bow = -Z; origin waterline amidships"))
    if not draft:
        PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
        (PREVIEW_DIR / "boat_validation.json").write_text(json.dumps(report, indent=2))
        print(f"[report] wrote {PREVIEW_DIR / 'boat_validation.json'}")

    # ---------------- save clean .blend (hero + hidden LOD1, no preview objects) ----------------
    if not args.no_save:
        ASSETS_BLEND.mkdir(parents=True, exist_ok=True)
        lod_coll.hide_render = True
        lod_coll.hide_viewport = True
        bpy.ops.wm.save_as_mainfile(filepath=str(ASSETS_BLEND / "boat.blend"))
        print(f"[save] {ASSETS_BLEND / 'boat.blend'}")

    # ---------------- previews ----------------
    res = (1280, 720) if draft else tuple(int(v) for v in args.res.lower().split("x"))
    samples = 32 if draft else args.samples
    outdir = "/tmp/boat_iter" if draft else str(PREVIEW_DIR)
    if not args.no_render and args.previews != "none":
        lod_coll.hide_viewport = False
        ctx = build_preview_scene(hero_coll, lod_coll)
        if args.previews == "all":
            names = list(PREVIEWS.keys())
        else:
            names = [n.strip() for n in args.previews.split(",") if n.strip()]
        if draft and args.previews == "all":
            names = ["hero_front", "hero_rear", "side", "top", "transom", "foils", "detail"]
        for n in names:
            if n not in PREVIEWS:
                print("unknown preview", n)
                continue
            render_preview(n, ctx, outdir, res=res, samples=samples, engine=args.engine, cpu=args.cpu,
                           post=not args.no_post)
    print(f"[done] total {time.time() - t_start:.1f}s")


if __name__ == "__main__":
    main()
