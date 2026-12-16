#!/usr/bin/env python3
"""
AETHERWAKE -- Gebaute Strukturen (Arbeitspaket 6.3)
====================================================
Single source of truth for the built-structure assets:

  assets/models/structures/rib_arch.glb              + rib_arch_col.glb
  assets/models/structures/dive_barrier.glb          + dive_barrier_col.glb
  assets/models/structures/jump_wall_a.glb           + jump_wall_a_col.glb
  assets/models/structures/jump_wall_b.glb           + jump_wall_b_col.glb
  assets/models/structures/city_tower_a.glb
  assets/models/structures/city_tower_b.glb
  assets/models/structures/city_tower_c.glb
  assets/models/structures/city_arch.glb
  assets/models/structures/gate_pylon.glb
  assets/models/structures/start_gate.glb
  assets/blender/structures.blend
  artifacts/asset_previews/structures_*.png
  artifacts/asset_previews/structures_report.json

Conventions (docs/ASSET_SPEC.md sec. 2/4):
  * Blender: +X right, +Y travel direction, +Z up; origin at waterline centre.
  * glTF export: Y-up, so Blender +Y becomes Godot -Z.
  * Only canonical material names from sec. 4 are exported.
  * One mesh node per GLB, no cameras/lights/animations, modifiers applied.

Usage (headless):
  /Applications/Blender.app/Contents/MacOS/Blender -b --factory-startup \
      -P tools/blender/build_structures.py -- [options]

Options:
  --only a,b,c       build only the named assets (no blend save / partial report)
  --skip-previews    build + export + validate + save .blend, skip rendering
  --skip-blend       do not write assets/blender/structures.blend
  --previews a,b     render only the named preview shots
  --samples N        EEVEE TAA samples for preview renders (default 64)
  --res WxH          preview resolution (default 1600x900)
  --list             list asset names and preview shot names
"""
import bpy
import bmesh
import sys
import os
import math
import json
import time
import struct
import argparse
import subprocess

import numpy as np
from mathutils import Vector

# ----------------------------------------------------------------------------
# Paths / CLI
# ----------------------------------------------------------------------------
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(SCRIPT_DIR, "..", ".."))
MODELS_DIR = os.path.join(ROOT, "assets", "models", "structures")
BLEND_DIR = os.path.join(ROOT, "assets", "blender")
PREVIEW_DIR = os.path.join(ROOT, "artifacts", "asset_previews")
BLEND_PATH = os.path.join(BLEND_DIR, "structures.blend")
REPORT_PATH = os.path.join(PREVIEW_DIR, "structures_report.json")

TAU = 2.0 * math.pi
PI = math.pi

# ----------------------------------------------------------------------------
# Canonical palette / materials (sec. 4)
# ----------------------------------------------------------------------------
MAT_ORDER = ["City_Ceramic", "City_Glass", "City_Emit", "Gate_Metal", "Gate_Energy",
             "Rock_Strata", "Rock_Glow"]

# hex colours are sRGB; converted to linear for Blender/glTF
CANONICAL_MATS = {
    # name: (hex, metallic, roughness, emission_hex or None, emission_strength, coat)
    "City_Ceramic": ("#E9E5DB", 0.05, 0.24, None, 0.0, 0.35),
    "City_Glass":   ("#1C97AB", 0.35, 0.08, "#1FB9C6", 0.45, 0.8),
    "City_Emit":    ("#36F2FF", 0.00, 0.30, "#36F2FF", 9.0, 0.0),
    "Gate_Metal":   ("#B7BEC4", 0.88, 0.24, None, 0.0, 0.25),
    "Gate_Energy":  ("#36F2FF", 0.00, 0.30, "#36F2FF", 11.0, 0.0),
    "Rock_Strata":  ("#BE7E6B", 0.00, 0.82, None, 0.0, 0.0),
    "Rock_Glow":    ("#FFAE74", 0.00, 0.45, "#FF9350", 8.0, 0.0),
}


def srgb_to_lin(c):
    c = np.asarray(c, dtype=np.float64)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def hex_lin(h, alpha=1.0):
    h = h.lstrip("#")
    rgb = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    lin = srgb_to_lin(rgb)
    return (float(lin[0]), float(lin[1]), float(lin[2]), alpha)


_CANON_MAT_CACHE = {}


def get_canonical_material(name):
    """Plain Principled PBR material exported into the GLBs (canonical name)."""
    if name in _CANON_MAT_CACHE:
        return _CANON_MAT_CACHE[name]
    hexcol, metallic, rough, emis, estr, coat = CANONICAL_MATS[name]
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    bsdf.inputs["Base Color"].default_value = hex_lin(hexcol)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Coat Weight"].default_value = coat
    bsdf.inputs["Coat Roughness"].default_value = 0.05
    if emis is not None:
        bsdf.inputs["Emission Color"].default_value = hex_lin(emis)
        bsdf.inputs["Emission Strength"].default_value = estr
    else:
        bsdf.inputs["Emission Strength"].default_value = 0.0
    mat.diffuse_color = hex_lin(hexcol)
    mat.metallic = metallic
    mat.roughness = rough
    _CANON_MAT_CACHE[name] = mat
    return mat


# ----------------------------------------------------------------------------
# Small numeric helpers
# ----------------------------------------------------------------------------
def nrm(v):
    v = np.asarray(v, dtype=np.float64)
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.maximum(n, 1e-12)


def lerp(a, b, t):
    return a + (b - a) * t


def clamp(x, a, b):
    return max(a, min(b, x))


def sstep(e0, e1, x):
    """Scalar smoothstep."""
    if e0 == e1:
        return 0.0 if x < e0 else 1.0
    t = clamp((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def sstep_arr(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def ease_in_out(t):
    t = clamp(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def ease_out(t):
    t = clamp(t, 0.0, 1.0)
    return 1.0 - (1.0 - t) ** 2


def polar(r, ang, z=0.0):
    return np.array([r * math.cos(ang), r * math.sin(ang), z], dtype=np.float64)


# ----------------------------------------------------------------------------
# Deterministic vectorised value noise / fbm
# ----------------------------------------------------------------------------
def _hash_u32(ix, iy, iz, seed):
    h = (ix.astype(np.int64) * 374761393 + iy.astype(np.int64) * 668265263
         + iz.astype(np.int64) * 1274126177 + int(seed) * 2246822519) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    h = (h ^ (h >> 16)) & 0xFFFFFFFF
    return h.astype(np.float64) / 4294967295.0


def vnoise3(p, seed=0):
    """Vectorised 3-D value noise in [0, 1]. p: array-like (..., 3)."""
    p = np.asarray(p, dtype=np.float64)
    i = np.floor(p).astype(np.int64)
    f = p - i
    u = f * f * f * (f * (f * 6.0 - 15.0) + 10.0)
    ix, iy, iz = i[..., 0], i[..., 1], i[..., 2]
    ux, uy, uz = u[..., 0], u[..., 1], u[..., 2]
    def c(dx, dy, dz):
        return _hash_u32(ix + dx, iy + dy, iz + dz, seed)
    x00 = c(0, 0, 0) * (1 - ux) + c(1, 0, 0) * ux
    x10 = c(0, 1, 0) * (1 - ux) + c(1, 1, 0) * ux
    x01 = c(0, 0, 1) * (1 - ux) + c(1, 0, 1) * ux
    x11 = c(0, 1, 1) * (1 - ux) + c(1, 1, 1) * ux
    y0 = x00 * (1 - uy) + x10 * uy
    y1 = x01 * (1 - uy) + x11 * uy
    return y0 * (1 - uz) + y1 * uz


def vnoise2(x, y, seed=0):
    p = np.stack([np.asarray(x, float), np.asarray(y, float), np.zeros_like(np.asarray(x, float))], axis=-1)
    return vnoise3(p, seed)


def fbm3(p, seed=0, octaves=4, lac=2.03, gain=0.5, ridged=False):
    """Fractal value noise in [0, 1] (ridge mode folds around 0.5)."""
    p = np.asarray(p, dtype=np.float64)
    acc = np.zeros(p.shape[:-1], dtype=np.float64)
    amp = 1.0
    norm = 0.0
    freq = 1.0
    for o in range(octaves):
        q = p * freq + np.array([13.7 * (o + 1), 7.3 * (o + 1), 4.1 * (o + 1)])
        n = vnoise3(q, seed + 131 * o)
        if ridged:
            n = 1.0 - np.abs(2.0 * n - 1.0)
        acc += amp * n
        norm += amp
        amp *= gain
        freq *= lac
    return acc / norm


def fbm1(x, seed=0, octaves=3, lac=2.0, gain=0.5):
    x = np.asarray(x, dtype=np.float64)
    acc = np.zeros_like(x)
    amp, norm, freq = 1.0, 0.0, 1.0
    for o in range(octaves):
        q = np.stack([x * freq, np.full_like(x, 3.1 * o + 1.7), np.full_like(x, 9.3 + 2.2 * o)], axis=-1)
        acc += amp * vnoise3(q, seed + 131 * o)
        norm += amp
        amp *= gain
        freq *= lac
    return acc / norm


def smooth_curve(ctrl, x):
    """Smooth 1-D interpolation (monotone cubic Hermite-ish / cosine between knots).
    ctrl: list of (x, y) sorted by x; scalar x allowed outside -> clamped."""
    xs = [c[0] for c in ctrl]
    ys = [c[1] for c in ctrl]
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    for i in range(len(xs) - 1):
        if xs[i] <= x <= xs[i + 1]:
            t = (x - xs[i]) / (xs[i + 1] - xs[i])
            t = t * t * (3 - 2 * t)
            return ys[i] + (ys[i + 1] - ys[i]) * t
    return ys[-1]


def smooth_curve_arr(ctrl, x):
    x = np.asarray(x, dtype=np.float64)
    xs = np.array([c[0] for c in ctrl], dtype=np.float64)
    ys = np.array([c[1] for c in ctrl], dtype=np.float64)
    out = np.interp(x, xs, ys)  # piecewise linear then smooth? use cubic smoothstep per segment
    # cubic smoothstep within each segment for C1-ish look
    idx = np.clip(np.searchsorted(xs, x) - 1, 0, len(xs) - 2)
    x0, x1 = xs[idx], xs[idx + 1]
    t = np.clip((x - x0) / np.maximum(x1 - x0, 1e-9), 0.0, 1.0)
    t = t * t * (3 - 2 * t)
    return ys[idx] + (ys[idx + 1] - ys[idx]) * t


def catmull_rom(ctrl, n, dim=3, closed=False):
    """Sample a Catmull-Rom spline through control points (uniform parameter)."""
    P = np.asarray(ctrl, dtype=np.float64)
    if P.ndim == 1:
        P = P[:, None]
    N = len(P)
    if closed:
        Q = np.vstack([P[-1], P, P[0], P[1]])
        segs = N
        ts = np.linspace(0, segs, n, endpoint=False)
    else:
        Q = np.vstack([2 * P[0] - P[1], P, 2 * P[-1] - P[-2]])
        segs = N - 1
        ts = np.linspace(0, segs, n, endpoint=True)
    out = np.zeros((n, P.shape[1]), dtype=np.float64)
    for k, t in enumerate(ts):
        i = min(int(math.floor(t)), segs - 1)
        u = t - i
        p0, p1, p2, p3 = Q[i], Q[i + 1], Q[i + 2], Q[i + 3]
        out[k] = 0.5 * ((2 * p1) + (-p0 + p2) * u + (2 * p0 - 5 * p1 + 4 * p2 - p3) * u * u
                        + (-p0 + 3 * p1 - 3 * p2 + p3) * u * u * u)
    return out


# ----------------------------------------------------------------------------
# Mesh builder
# ----------------------------------------------------------------------------
class MB:
    """Accumulates vertices / faces / per-face material names, then bakes a
    single Blender mesh object (one mesh node per GLB)."""

    def __init__(self):
        self.verts = []
        self.faces = []
        self.mats = []

    # -- low level -----------------------------------------------------------
    def add(self, verts, faces, mat):
        base = len(self.verts)
        self.verts.extend(tuple(float(c) for c in v) for v in verts)
        if isinstance(mat, str):
            mats = [mat] * len(faces)
        else:
            mats = list(mat)
            assert len(mats) == len(faces), (len(mats), len(faces))
        self.faces.extend(tuple(base + int(i) for i in f) for f in faces)
        self.mats.extend(mats)
        return base

    # -- lofted tube/ring surfaces ------------------------------------------
    def add_loft(self, rings, mat, closed_ring=True, closed_path=False,
                 cap_start=True, cap_end=True, mat_fn=None, cap_mat=None,
                 cap_start_center=None, cap_end_center=None):
        """rings: (M, K, 3). mat: str or mat_fn(i, j) -> material name."""
        rings = np.asarray(rings, dtype=np.float64)
        M, K = rings.shape[0], rings.shape[1]
        base = len(self.verts)
        self.verts.extend(map(tuple, rings.reshape(-1, 3).tolist()))
        faces = []
        mats = []
        jmax = K if closed_ring else K - 1
        imax = M if closed_path else M - 1
        for i in range(imax):
            i2 = (i + 1) % M
            for j in range(jmax):
                j2 = (j + 1) % K
                faces.append((base + i * K + j, base + i * K + j2,
                              base + i2 * K + j2, base + i2 * K + j))
                mats.append(mat_fn(i, j) if mat_fn else mat)
        cm = cap_mat or (mat if isinstance(mat, str) else "City_Ceramic")
        if cap_start and not closed_path:
            c = rings[0].mean(axis=0) if cap_start_center is None else np.asarray(cap_start_center)
            ci = len(self.verts)
            self.verts.append(tuple(c))
            for j in range(K if closed_ring else K - 1):
                j2 = (j + 1) % K
                faces.append((ci, base + j2, base + j))
                mats.append(cm)
        if cap_end and not closed_path:
            c = rings[-1].mean(axis=0) if cap_end_center is None else np.asarray(cap_end_center)
            ci = len(self.verts)
            self.verts.append(tuple(c))
            base_end = base + (M - 1) * K
            for j in range(K if closed_ring else K - 1):
                j2 = (j + 1) % K
                faces.append((ci, base_end + j, base_end + j2))
                mats.append(cm)
        self.faces.extend(faces)
        self.mats.extend(mats)
        return base

    # -- tube along a 3D path (parallel transport frame) ---------------------
    def add_tube(self, points, radii, sides=10, mat="City_Ceramic", cap_start=True,
                 cap_end=True, up=(0.0, 0.0, 1.0), closed_path=False, mat_fn=None,
                 p=2.0, twist=None):
        """radii: scalar, (M,), or (M,2) [radial_n, binormal]. Elliptical
        cross-section via superellipse exponent p (2 = ellipse, >2 = boxier)."""
        P = np.asarray(points, dtype=np.float64)
        M = len(P)
        if closed_path:
            T = np.roll(P, -1, axis=0) - np.roll(P, 1, axis=0)
        else:
            T = np.zeros_like(P)
            T[1:-1] = P[2:] - P[:-2]
            T[0] = P[1] - P[0]
            T[-1] = P[-1] - P[-2]
        T = nrm(T)
        R = np.asarray(radii, dtype=np.float64)
        if R.ndim == 0:
            rn = np.full(M, float(R))
            rb = np.full(M, float(R))
        elif R.ndim == 1:
            rn = R.copy()
            rb = R.copy()
        else:
            rn = R[:, 0].copy()
            rb = R[:, 1].copy()
        # parallel transport frame
        N = np.zeros_like(P)
        hint = np.asarray(up, dtype=np.float64)
        n0 = hint - T[0] * np.dot(hint, T[0])
        if np.linalg.norm(n0) < 1e-4:
            n0 = np.array([1.0, 0.0, 0.0]) - T[0] * T[0][0]
        N[0] = nrm(n0)
        for i in range(1, M):
            v = N[i - 1] - T[i] * np.dot(N[i - 1], T[i])
            if np.linalg.norm(v) < 1e-6:
                v = np.array([1.0, 0.0, 0.0]) - T[i] * T[i][0]
            N[i] = nrm(v)
        B = np.cross(T, N)
        rings = np.zeros((M, sides, 3), dtype=np.float64)
        for i in range(M):
            tw = 0.0 if twist is None else twist[i]
            for j in range(sides):
                a = TAU * j / sides + tw
                ca, sa = math.cos(a), math.sin(a)
                if abs(p - 2.0) < 1e-6:
                    qn, qb = ca, sa
                else:
                    qn = math.copysign(abs(ca) ** (2.0 / p), ca)
                    qb = math.copysign(abs(sa) ** (2.0 / p), sa)
                rings[i, j] = P[i] + N[i] * (rn[i] * qn) + B[i] * (rb[i] * qb)
        return self.add_loft(rings, mat, closed_ring=True, closed_path=closed_path,
                             cap_start=cap_start, cap_end=cap_end, mat_fn=mat_fn,
                             cap_start_center=P[0], cap_end_center=P[-1])

    # -- elliptical cross-section swept along explicit radial frames ----------
    def add_rib(self, path, radial, half_r, half_t, sides=12, mat="City_Ceramic",
                p=2.0, cap_start=True, cap_end=True, mat_fn=None, twist=None):
        """Sweep a cross-section (radial half-axis half_r, tangential half-axis
        half_t) along path with explicit outward radial unit vectors."""
        P = np.asarray(path, dtype=np.float64)
        M = len(P)
        Rad = nrm(np.asarray(radial, dtype=np.float64))
        hr = np.broadcast_to(np.asarray(half_r, dtype=np.float64), (M,)).copy()
        ht = np.broadcast_to(np.asarray(half_t, dtype=np.float64), (M,)).copy()
        # tangential axis is horizontal (perpendicular to the radial dir), so
        # rib rings stay horizontal and bases/tips sit exactly at their z.
        Tang = np.cross(Rad, np.array([0.0, 0.0, 1.0]))
        Tang = nrm(Tang)
        rings = np.zeros((M, sides, 3), dtype=np.float64)
        for i in range(M):
            for j in range(sides):
                a = TAU * j / sides + (0.0 if twist is None else twist[i])
                ca, sa = math.cos(a), math.sin(a)
                if abs(p - 2.0) < 1e-6:
                    qn, qb = ca, sa
                else:
                    qn = math.copysign(abs(ca) ** (2.0 / p), ca)
                    qb = math.copysign(abs(sa) ** (2.0 / p), sa)
                rings[i, j] = P[i] + Rad[i] * (hr[i] * qn) + Tang[i] * (ht[i] * qb)
        return self.add_loft(rings, mat, closed_ring=True, closed_path=False,
                             cap_start=cap_start, cap_end=cap_end, mat_fn=mat_fn,
                             cap_start_center=P[0], cap_end_center=P[-1])

    # -- closed thin shell from an outer grid (glass sails / membranes) ------
    def add_shell(self, grid, thickness, mat="City_Glass", inward=None, rim_mat=None,
                  offset_dir=None):
        """grid: (U, V, 3) outer surface. Creates a closed thin lens: outer skin,
        inner skin offset by -normal*thickness (or along inward dir), plus rim.
        inward: optional (U,V,3) or (3,) direction suggesting the inside."""
        G = np.asarray(grid, dtype=np.float64)
        U, V = G.shape[0], G.shape[1]
        dU = np.gradient(G, axis=0)
        dV = np.gradient(G, axis=1)
        Nn = nrm(np.cross(dU, dV))
        if offset_dir is not None:
            od = nrm(np.asarray(offset_dir, dtype=np.float64))
            od = np.broadcast_to(od, G.shape)
            # make normal consistent with offset_dir
            sgn = np.sign(np.sum(Nn * od, axis=-1, keepdims=True))
            sgn[sgn == 0] = 1.0
            Nn = Nn * sgn
            inner = G - od * thickness
        else:
            inner = G - Nn * thickness
        base = len(self.verts)
        self.verts.extend(map(tuple, G.reshape(-1, 3).tolist()))
        self.verts.extend(map(tuple, inner.reshape(-1, 3).tolist()))
        faces = []
        mats = []
        def idx(layer, i, j):
            return base + layer * U * V + i * V + j
        for i in range(U - 1):
            for j in range(V - 1):
                faces.append((idx(0, i, j), idx(0, i + 1, j), idx(0, i + 1, j + 1), idx(0, i, j + 1)))
                mats.append(mat)
                faces.append((idx(1, i, j), idx(1, i, j + 1), idx(1, i + 1, j + 1), idx(1, i + 1, j)))
                mats.append(mat)
        rm = rim_mat or mat
        # rim: 4 borders
        for i in range(U - 1):
            faces.append((idx(0, i, 0), idx(0, i + 1, 0), idx(1, i + 1, 0), idx(1, i, 0)))
            mats.append(rm)
            faces.append((idx(0, i, V - 1), idx(1, i, V - 1), idx(1, i + 1, V - 1), idx(0, i + 1, V - 1)))
            mats.append(rm)
        for j in range(V - 1):
            faces.append((idx(0, 0, j), idx(1, 0, j), idx(1, 0, j + 1), idx(0, 0, j + 1)))
            mats.append(rm)
            faces.append((idx(0, U - 1, j), idx(0, U - 1, j + 1), idx(1, U - 1, j + 1), idx(1, U - 1, j)))
            mats.append(rm)
        self.faces.extend(faces)
        self.mats.extend(mats)

    # -- simple axis-aligned box ---------------------------------------------
    def add_box(self, x0, x1, y0, y1, z0, z1, mat="Rock_Strata"):
        v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
             (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
        f = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
        self.add(v, f, mat)

    # -- icosphere helper ------------------------------------------------------
    def add_ico(self, center, size, mat="Rock_Strata", subdiv=2, noise_amp=0.3, seed=0,
                strata=0.0, freq=1.2, rot=None, top_clamp=None, rough_pow=1.0,
                clamp_x=None, clamp_y=None, clamp_box=None):
        """Anisotropic displaced icosphere boulder / rock lump."""
        V, F = ico_sphere(subdiv)
        c = np.asarray(center, dtype=np.float64)
        s = np.asarray(size, dtype=np.float64) if np.ndim(size) else np.full(3, float(size))
        P = V.copy()
        if rot is not None:
            P = P @ np.asarray(rot, dtype=np.float64).T
        pw = np.clip(np.abs(P), 1e-9, None) ** rough_pow
        # radial noise
        q = P * freq + np.array([seed * 1.37, seed * 0.73, seed * 2.11])
        n = fbm3(q, seed, octaves=4, ridged=True) - 0.5
        n2 = fbm3(P * (freq * 2.7) + 5.1, seed + 77, octaves=2) - 0.5
        disp = 1.0 + noise_amp * (1.3 * n + 0.55 * n2)
        P = P * disp[:, None]
        if strata > 0.0:
            # horizontal stratification: quantise z -> shift x/y in bands
            zb = P[:, 2] * (2.2 / max(s[2], 1e-6) * 2.0)
            band = np.floor(zb + 0.35 * n)
            hx = _hash_u32(band.astype(np.int64), np.full_like(band, 7, dtype=np.int64),
                           np.full_like(band, 3, dtype=np.int64), seed + 5) - 0.5
            hy = _hash_u32(band.astype(np.int64), np.full_like(band, 11, dtype=np.int64),
                           np.full_like(band, 5, dtype=np.int64), seed + 9) - 0.5
            P[:, 0] += strata * hx * 0.55
            P[:, 1] += strata * hy * 0.55
        P = P * s[None, :] + c[None, :]
        if top_clamp is not None:
            P[:, 2] = np.minimum(P[:, 2], top_clamp)
        if clamp_x is not None:
            P[:, 0] = np.clip(P[:, 0], -clamp_x, clamp_x)
        if clamp_y is not None:
            P[:, 1] = np.clip(P[:, 1], -clamp_y, clamp_y)
        if clamp_box is not None:
            P = np.clip(P, np.asarray(clamp_box[0], dtype=np.float64), np.asarray(clamp_box[1], dtype=np.float64))
        self.add(P, F, mat)

    # -- finalize -------------------------------------------------------------
    def tri_count(self):
        return sum(max(len(f) - 2, 0) for f in self.faces)


_ICO_CACHE = {}


def ico_sphere(subdiv=2):
    if subdiv in _ICO_CACHE:
        return _ICO_CACHE[subdiv]
    phi = (1.0 + 5.0 ** 0.5) / 2.0
    V = np.array([(-1, phi, 0), (1, phi, 0), (-1, -phi, 0), (1, -phi, 0),
                  (0, -1, phi), (0, 1, phi), (0, -1, -phi), (0, 1, -phi),
                  (phi, 0, -1), (phi, 0, 1), (-phi, 0, -1), (-phi, 0, 1)], dtype=np.float64)
    V = nrm(V)
    F = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11),
         (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6), (7, 1, 8),
         (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9),
         (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1)]
    verts = [tuple(v) for v in V]
    faces = F
    for _ in range(subdiv):
        cache = {}
        nf = []
        def mid(a, b):
            k = (a, b) if a < b else (b, a)
            if k not in cache:
                m = (np.array(verts[a]) + np.array(verts[b])) * 0.5
                m = m / np.linalg.norm(m)
                verts.append(tuple(m))
                cache[k] = len(verts) - 1
            return cache[k]
        for a, b, c in faces:
            ab, bc, ca = mid(a, b), mid(b, c), mid(c, a)
            nf.extend([(a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)])
        faces = nf
    V2 = np.array(verts, dtype=np.float64)
    _ICO_CACHE[subdiv] = (V2, faces)
    return V2, faces


# ----------------------------------------------------------------------------
# Blender object creation / export
# ----------------------------------------------------------------------------
def mb_to_object(name, mb, collection, sharp_angle=45.0, flat=False):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(mb.verts, [], mb.faces)
    mesh.validate(verbose=False)
    mesh.update()
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    used = [m for m in MAT_ORDER if m in set(mb.mats)]
    assert used, "no materials in mesh %s" % name
    for m in used:
        mesh.materials.append(get_canonical_material(m))
    mi = {m: i for i, m in enumerate(used)}
    mesh.polygons.foreach_set("material_index", [mi[m] for m in mb.mats])
    mesh.polygons.foreach_set("use_smooth", [not flat] * len(mesh.polygons))
    if (not flat) and sharp_angle is not None:
        mesh.set_sharp_from_angle(angle=math.radians(sharp_angle))
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def export_glb(obj, filepath):
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    bpy.ops.object.select_all(action="DESELECT")
    obj.hide_set(False)
    obj.hide_viewport = False
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.gltf(
        filepath=filepath,
        export_format="GLB",
        use_selection=True,
        export_apply=True,
        export_yup=True,
        export_animations=False,
        export_cameras=False,
        export_lights=False,
        export_materials="EXPORT",
        export_normals=True,
        export_texcoords=True,
        export_tangents=False,
        export_skins=False,
        export_morph=False,
        export_extras=False,
        export_shared_accessors=False,
        export_vertex_color="NONE",
        check_existing=False,
    )
    size = os.path.getsize(filepath)
    return size


# ----------------------------------------------------------------------------
# GLB inspection / validation
# ----------------------------------------------------------------------------
def read_glb(path):
    with open(path, "rb") as f:
        data = f.read()
    magic, ver, length = struct.unpack_from("<III", data, 0)
    assert magic == 0x46546C67, "not a GLB: %s" % path
    off = 12
    gltf = None
    binc = b""
    while off < length:
        clen, ctype = struct.unpack_from("<II", data, off)
        off += 8
        chunk = data[off:off + clen]
        off += clen
        if ctype == 0x4E4F534A:
            gltf = json.loads(chunk.decode("utf-8"))
        elif ctype == 0x004E4942:
            binc = chunk
    return gltf, binc


_CTYPE = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
_NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def glb_accessor(gltf, binc, idx):
    acc = gltf["accessors"][idx]
    bv = gltf["bufferViews"][acc["bufferView"]]
    dt = np.dtype(_CTYPE[acc["componentType"]]).newbyteorder("<")
    ncomp = _NCOMP[acc["type"]]
    count = acc["count"]
    start = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    stride = bv.get("byteStride", dt.itemsize * ncomp)
    if stride == dt.itemsize * ncomp:
        arr = np.frombuffer(binc, dtype=dt, count=count * ncomp, offset=start).reshape(count, ncomp)
    else:
        arr = np.zeros((count, ncomp), dtype=dt)
        for i in range(count):
            arr[i] = np.frombuffer(binc, dtype=dt, count=ncomp, offset=start + i * stride)
    return arr


def inspect_glb(path):
    """Parse exported GLB back: node/material names, triangles, geometry in
    Blender coordinates (x, -z, y) and GLB coordinates."""
    gltf, binc = read_glb(path)
    info = {
        "file": os.path.basename(path),
        "bytes": os.path.getsize(path),
        "nodes": [n.get("name", "") for n in gltf.get("nodes", [])],
        "meshes": len(gltf.get("meshes", [])),
        "materials": [m.get("name", "") for m in gltf.get("materials", [])],
        "cameras": len(gltf.get("cameras", [])),
        "lights": len(gltf.get("extensions", {}).get("KHR_lights_punctual", {}).get("lights", [])),
        "animations": len(gltf.get("animations", [])),
        "skins": len(gltf.get("skins", [])),
        "images": len(gltf.get("images", [])),
        "textures": len(gltf.get("textures", [])),
        "extensions_used": gltf.get("extensionsUsed", []),
        "triangles": 0,
        "vertices": 0,
        "primitives": 0,
        "attributes": set(),
        "glb_pos_min": None,
        "glb_pos_max": None,
    }
    pos_all = []
    tri_all = []
    v_off = 0
    for mesh in gltf.get("meshes", []):
        for prim in mesh.get("primitives", []):
            info["primitives"] += 1
            attrs = prim.get("attributes", {})
            info["attributes"].update(attrs.keys())
            pos = glb_accessor(gltf, binc, attrs["POSITION"]).astype(np.float64)
            info["vertices"] += len(pos)
            assert prim.get("mode", 4) == 4, "non-triangle primitive"
            if "indices" in prim:
                idx = glb_accessor(gltf, binc, prim["indices"]).reshape(-1).astype(np.int64)
            else:
                idx = np.arange(len(pos), dtype=np.int64)
            tris = idx.reshape(-1, 3) + v_off
            pos_all.append(pos)
            tri_all.append(tris)
            v_off += len(pos)
    if pos_all:
        P_glb = np.concatenate(pos_all, axis=0)
        T = np.concatenate(tri_all, axis=0)
        info["glb_pos_min"] = [round(float(v), 4) for v in P_glb.min(axis=0)]
        info["glb_pos_max"] = [round(float(v), 4) for v in P_glb.max(axis=0)]
        # back to Blender coordinates: glTF (x, y, z) = Blender (x, z, -y)
        P_bl = np.stack([P_glb[:, 0], -P_glb[:, 2], P_glb[:, 1]], axis=1)
        info["triangles"] = int(len(T))
        info["_pos"] = P_bl
        info["_tris"] = T
        info["_glb_pos"] = P_glb
    info["attributes"] = sorted(info["attributes"])
    info["nodes"] = [n for n in info["nodes"] if n]
    return info


# ---- exact triangle / AABB intersection (SAT) ------------------------------
def _tris_hit_box(P, T, bmin, bmax, eps=0.0):
    """Return indices of triangles that intersect the axis-aligned box."""
    bmin = np.asarray(bmin, dtype=np.float64)
    bmax = np.asarray(bmax, dtype=np.float64)
    tv = P[T]  # (N,3,3)
    tmin = tv.min(axis=1)
    tmax = tv.max(axis=1)
    cand = np.where(np.all(tmax >= bmin - 1e-9, axis=1) & np.all(tmin <= bmax + 1e-9, axis=1))[0]
    if len(cand) == 0:
        return cand
    c = 0.5 * (bmin + bmax)
    h = 0.5 * (bmax - bmin)
    V = tv[cand] - c[None, None, :]  # (C,3,3)
    e0 = V[:, 1] - V[:, 0]
    e1 = V[:, 2] - V[:, 1]
    e2 = V[:, 0] - V[:, 2]
    # 3 box axes
    sep = np.zeros(len(cand), dtype=bool)
    for ax in range(3):
        sep |= (V[:, :, ax].min(axis=1) > h[ax]) | (V[:, :, ax].max(axis=1) < -h[ax])
    # tri normal
    n = np.cross(e0, e1)
    r = h[0] * np.abs(n[:, 0]) + h[1] * np.abs(n[:, 1]) + h[2] * np.abs(n[:, 2])
    d = np.abs(np.einsum("ij,ij->i", n, V[:, 0]))
    sep |= d > r + 1e-12
    axes_box = np.eye(3)
    edges = [e0, e1, e2]
    for e in edges:
        for ax in range(3):
            a = np.cross(e, axes_box[ax])
            ra = h[0] * np.abs(a[:, 0]) + h[1] * np.abs(a[:, 1]) + h[2] * np.abs(a[:, 2])
            p0 = np.einsum("ij,ij->i", a, V[:, 0])
            p1 = np.einsum("ij,ij->i", a, V[:, 1])
            p2 = np.einsum("ij,ij->i", a, V[:, 2])
            pmin = np.minimum(np.minimum(p0, p1), p2)
            pmax = np.maximum(np.maximum(p0, p1), p2)
            sep |= (pmin > ra + 1e-12) | (pmax < -ra - 1e-12)
    return cand[~sep]


def clearance_test(pos, tris, xh, z0, z1, yh=None, label=""):
    """Check that the axis-aligned box |x| < xh, z in (z0, z1) is completely
    free of geometry (full depth in Y if yh is None)."""
    yh_eff = 1e9 if yh is None else yh
    bmin = (-xh, -yh_eff, z0)
    bmax = (xh, yh_eff, z1)
    hits = _tris_hit_box(pos, tris, bmin, bmax)
    return {"label": label, "box": {"x_half": xh, "y_half": None if yh is None else yh,
                                    "z_min": z0, "z_max": z1},
            "intersecting_triangles": int(len(hits)), "clear": bool(len(hits) == 0)}


def bbox_of(pos):
    return {"min": [round(float(v), 4) for v in pos.min(axis=0)],
            "max": [round(float(v), 4) for v in pos.max(axis=0)],
            "size": [round(float(v), 4) for v in (pos.max(axis=0) - pos.min(axis=0))]}


def tri_signature(pos, tris, sampler=None):
    """Deterministic sample of points on the surface (vertices + centroids +
    edge midpoints) used for extra clearance assertions."""
    pts = [pos]
    c = pos[tris].mean(axis=1)
    pts.append(c)
    return np.concatenate(pts, axis=0)


# ----------------------------------------------------------------------------
# Output registry
# ----------------------------------------------------------------------------
ASSET_OBJECTS = {}      # asset key -> list of (object, filename, kind)
ASSET_RESULTS = {}      # asset key -> dict with facts for the report


def _ensure_dir(path):
    os.makedirs(path, exist_ok=True)


# === BUILDERS_APPEND_HERE ===
# ============================================================================
# REGISTRIES
# ============================================================================
BUILDERS = {}
SHOTS = {}
EXPECTED = {}
SPECIFIC_CHECKS = {}


def asset_builder(key):
    def deco(fn):
        BUILDERS[key] = fn
        return fn
    return deco


def preview_shot(key, assets, file=None, res=None):
    def deco(fn):
        SHOTS[key] = {"fn": fn, "assets": list(assets), "file": file or ("structures_" + key + ".png"),
                      "res": res}
        return fn
    return deco


# ============================================================================
# ROCK KIT
# ============================================================================
def add_vein(mb, ctrl, face=None, radius=0.13, mat="Rock_Glow", sides=6, seed=0,
             densify=0.7, jitter=0.10, clamp=None):
    """Jagged glowing vein. ctrl: list of (x,y,z) control points; if face is a
    callable(x,z)->y, y is re-projected onto the rock face."""
    P = np.asarray(ctrl, dtype=np.float64)
    rng = np.random.default_rng(seed)
    pts = []
    for i in range(len(P) - 1):
        a, b = P[i], P[i + 1]
        n = max(int(np.ceil(np.linalg.norm(b - a) / densify)), 2)
        for k in range(n):
            t = k / n
            pts.append(a + (b - a) * t)
    pts.append(P[-1])
    pts = np.array(pts, dtype=np.float64)
    if face is not None:
        pts[1:-1, 0] += rng.normal(0, jitter * 0.6, len(pts) - 2)
        pts[1:-1, 2] += rng.normal(0, jitter, len(pts) - 2)
        pts[:, 1] = np.array([face(p[0], p[2]) for p in pts])
    else:
        pts[1:-1] += rng.normal(0, jitter, (len(pts) - 2, 3))
    if clamp is not None:
        lo = np.array(clamp[0], dtype=np.float64)
        hi = np.array(clamp[1], dtype=np.float64)
        pts = np.clip(pts, lo, hi)
    n = len(pts)
    rr = radius * (0.55 + 0.55 * (0.5 + 0.5 * np.sin(np.linspace(0, 9.0, n) + seed * 0.7)))
    mb.add_tube(pts, np.stack([rr, rr * 0.8], axis=1), sides=sides, mat=mat, up=(0, 0, 1))


def add_crystal_shard(mb, base, tip, width=0.35, mat="Rock_Glow", seed=0, clamp=None):
    """Small hexagonal glowing crystal prism between base and tip."""
    base = np.asarray(base, float)
    tip = np.asarray(tip, float)
    axis = tip - base
    L = np.linalg.norm(axis)
    if L < 1e-6:
        return
    T = axis / L
    ref = np.array([0.0, 0.0, 1.0]) if abs(T[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    U = nrm(np.cross(T, ref))
    V = np.cross(T, U)
    sides = 6
    rng = np.random.default_rng(seed)
    rings = []
    for t, w in [(0.0, 0.55), (0.25, 1.0), (0.72, 0.82), (1.0, 0.05)]:
        c = base + axis * t
        ring = []
        for j in range(sides):
            a = TAU * j / sides + 0.3
            r = width * w * (0.82 + 0.36 * rng.random())
            ring.append(c + U * (r * math.cos(a)) + V * (r * math.sin(a)))
        rings.append(ring)
    R = np.array(rings)
    if clamp is not None:
        R = np.clip(R, np.array(clamp[0], float), np.array(clamp[1], float))
        tip = np.clip(np.asarray(tip, float), np.array(clamp[0], float), np.array(clamp[1], float))
    mb.add_loft(R, mat, closed_ring=True, cap_start=True, cap_end=True,
                cap_end_center=tip)


# ============================================================================
# JUMP WALLS (Riffkämme) -- 26 m wide, 11 m deep, crest 5.0 m / 5.6 m
# ============================================================================
JW_HALF_X = 13.0
JW_HALF_Y = 5.5
JW_Z_BASE = -6.0
JW_END_TOP = 2.25
JW_TILE = 26.0

_JW_F = np.array([0.00, 0.07, 0.14, 0.21, 0.28, 0.35, 0.42, 0.49, 0.56, 0.63,
                  0.70, 0.77, 0.83, 0.89, 0.94, 0.975])
# overhanging above-water ledge: bulge max at f=0.83..0.89 (~z 3 m), tucked-in base
_JW_Y = np.array([-3.50, -3.85, -4.05, -4.20, -4.35, -4.55, -4.45, -4.55, -4.70,
                  -4.90, -5.05, -5.20, -5.32, -5.26, -4.35, -2.60])


def jw_crest(x, top):
    """Crest height C(x): even plateau |x|<=8 at ~top, low saddle at the seam
    |x|=13; periodic with 26 m so tiles at 26 m spacing match exactly."""
    ax = abs(x)
    w = sstep(8.0, 12.5, ax)
    cen = top - 0.16 * (0.5 - 0.5 * math.cos(TAU * 3.0 * (x + 0.75) / JW_TILE))
    end = JW_END_TOP + 0.16 * math.cos(TAU * 2.0 * x / JW_TILE + 0.9)
    return cen + (end - cen) * w


def jw_crest_y(x):
    xi = TAU * x / JW_TILE
    return (0.85 * math.sin(2.0 * xi + 1.1) + 0.45 * math.sin(5.0 * xi + 0.25)
            + 0.22 * math.sin(3.0 * xi + 2.2))


def jw_face_y(x, z, side, top, seed):
    """Signed y of the rock face (front side=-1, back side=+1) at (x,z)."""
    x_arr = np.asarray(x, dtype=np.float64)
    z_arr = np.asarray(z, dtype=np.float64)
    C = np.vectorize(lambda v: jw_crest(float(v), top))(x_arr) if np.ndim(x_arr) else jw_crest(float(x_arr), top)
    C = np.broadcast_to(np.asarray(C, dtype=np.float64), np.broadcast(x_arr, z_arr).shape)
    x_arr, z_arr = np.broadcast_arrays(x_arr, z_arr)
    H = np.maximum(C - JW_Z_BASE, 1e-6)
    f = np.clip((z_arr - JW_Z_BASE) / H, 0.0, 1.0)
    mag = -np.interp(f, _JW_F, _JW_Y)
    xi = TAU * x_arr / JW_TILE
    c1, s1 = np.cos(xi), np.sin(xi)
    p1 = np.stack([c1 * 2.3 + 7.3, s1 * 2.3 + 3.1, z_arr * 0.58], axis=-1)
    n1 = fbm3(p1, seed + (0 if side < 0 else 37), octaves=3)
    p2 = np.stack([c1 * 5.9 + 1.9, s1 * 5.9 + 8.4, z_arr * 1.85 + 2.0], axis=-1)
    n2 = fbm3(p2, seed + 59 + (0 if side < 0 else 23), octaves=2)
    phi = TAU * (3.3 * f + 0.17 * (c1 * 0.6 + s1 * 0.8) + 0.08 * (c1 * 2.0 - s1 * 1.3))
    ledge = np.sin(phi)
    env = np.sin(np.clip(f, 0.0, 1.0) * PI) ** 0.55
    jag = 0.64 * (n1 - 0.5) + 0.32 * (n2 - 0.5) + 0.34 * ledge * env
    mag = np.clip(mag + jag, 2.3, 5.44)
    return side * mag


def jw_ring(x, top, seed):
    C = jw_crest(x, top)
    H = C - JW_Z_BASE
    zs = JW_Z_BASE + _JW_F * H
    xa = np.full_like(_JW_F, x)
    yf = jw_face_y(xa, zs, -1, top, seed)
    yb = jw_face_y(xa, zs, 1, top, seed)
    envx = 1.0 - sstep(12.1, 13.0, abs(x))
    front = np.stack([xa, yf, zs], axis=-1)
    back = np.stack([xa, yb, zs], axis=-1)
    for side_idx, arr in ((0, front), (1, back)):
        jit = envx * (0.16 * np.sin(TAU * (_JW_F * 1.7 + 0.35) + side_idx * 1.1)
                      + 0.10 * np.sin(TAU * _JW_F * 3.9 + x * 0.9 + side_idx * 2.3))
        arr[:, 0] = np.clip(arr[:, 0] + jit, -JW_HALF_X, JW_HALF_X)
    crest = np.array([[x + envx * 0.10 * math.sin(2.3 * x + 0.4), jw_crest_y(x), C]])
    bottom = np.array([[x, 2.0, JW_Z_BASE], [x, 0.0, JW_Z_BASE], [x, -2.0, JW_Z_BASE]])
    ring = np.vstack([front, crest, back[::-1], bottom])
    return ring


def build_jump_wall(top, seed, variant):
    def build():
        mb = MB()
        stations = np.linspace(-JW_HALF_X, JW_HALF_X, 105)
        rings = np.array([jw_ring(float(x), top, seed) for x in stations])
        mb.add_loft(rings, "Rock_Strata", closed_ring=True, cap_start=True, cap_end=True)
        rng = np.random.default_rng(seed + 5)
        sx_off = 0.0 if variant == "a" else 0.35
        # end horns (frame the seam saddle, rise to ~top)
        for sx in (-1.0, 1.0):
            x0 = sx * (10.70 + 0.20 * rng.random())
            sz_ = 1.95 + 0.25 * rng.random()
            mb.add_ico((x0, 0.35 * sx + 0.3, top - sz_ * 1.30 + 0.12), (1.05 + 0.15 * rng.random(), 1.55, sz_),
                       subdiv=2, noise_amp=0.44, seed=seed + 11 + int(sx + 2), strata=0.22,
                       freq=2.1, top_clamp=top, clamp_x=JW_HALF_X - 0.05, clamp_y=JW_HALF_Y - 0.01)
        # central crest teeth (reach exactly the top edge)
        teeth = [(-7.4 + sx_off, -0.35, (0.95, 1.20, 1.75), -0.35),
                 (-3.6, -0.20, (0.85, 1.15, 1.45), 0.25),
                 (0.4 - sx_off, -0.30, (0.80, 1.10, 1.55), -0.20),
                 (4.1 + sx_off, -0.22, (1.05, 1.30, 1.95), 0.20),
                 (7.9 - sx_off, -0.30, (0.90, 1.20, 1.65), -0.15)]
        for (x0, yo, szs, zoff) in teeth:
            mb.add_ico((x0, yo, top - szs[2] * 1.28), szs, subdiv=2, noise_amp=0.44,
                       seed=seed + 23 + int(x0 * 3), strata=0.20, freq=2.0,
                       top_clamp=top, clamp_x=JW_HALF_X - 0.05, clamp_y=JW_HALF_Y - 0.01)
        # horizontal strata plates jutting from the front face
        for i, (xs, zs, szs) in enumerate([(-11.6, 2.3, (1.7, 0.50, 0.34)),
                                           (-7.4, 3.2, (2.4, 0.54, 0.36)),
                                           (-2.6, 0.9, (2.2, 0.52, 0.34)),
                                           (1.8, 2.6, (2.5, 0.56, 0.38)),
                                           (6.4, 3.6, (2.1, 0.52, 0.34)),
                                           (10.6, 1.9, (1.9, 0.54, 0.38))]):
            yf = float(jw_face_y(np.array([xs]), np.array([zs]), -1, top, seed)[0])
            yc = min(yf + 0.62, -(JW_HALF_Y - 0.02) + 0.78 * 1.35)
            mb.add_ico((xs, yc, zs), szs, subdiv=2, noise_amp=0.34,
                       seed=seed + 181 + i * 7, strata=0.18, freq=2.6,
                       top_clamp=top, clamp_x=JW_HALF_X - 0.06, clamp_y=JW_HALF_Y - 0.02,
                       rot=np.array([[math.cos(0.10 * (i - 2)), -math.sin(0.10 * (i - 2)), 0],
                                     [math.sin(0.10 * (i - 2)), math.cos(0.10 * (i - 2)), 0],
                                     [0, 0, 1.0]]))
        # back slope crags
        for i, (xs, ys, zs, szs) in enumerate([(-10.6, 3.4, 2.3, (1.25, 1.15, 2.15)),
                                               (-4.8, 3.9, 2.7, (1.35, 1.20, 2.3)),
                                               (2.6, 3.7, 2.5, (1.25, 1.15, 2.2)),
                                               (8.6, 3.5, 2.2, (1.15, 1.10, 2.05))]):
            mb.add_ico((xs, ys, top - szs[2] * 1.30 + 0.10), szs, subdiv=2, noise_amp=0.48,
                       seed=seed + 205 + i * 7, strata=0.34, freq=1.9, top_clamp=top,
                       clamp_x=JW_HALF_X - 0.05, clamp_y=JW_HALF_Y - 0.02)
        # front strata shelves / outcrops (clamped to depth <= 5.5)
        shelves = [(-10.3 + sx_off, 1.05, (1.75, 0.62, 0.46)),
                   (-6.2, 2.35, (2.05, 0.66, 0.50)),
                   (-1.4 + sx_off, 1.55, (1.85, 0.62, 0.44)),
                   (3.9, 2.95, (1.60, 0.58, 0.42)),
                   (8.6 - sx_off, 1.35, (1.95, 0.64, 0.48)),
                   (11.0, 0.70, (1.10, 0.58, 0.62))]
        for i, (xs, zs, szs) in enumerate(shelves):
            yf = float(jw_face_y(np.array([xs]), np.array([zs]), -1, top, seed)[0])
            yc = min(yf + 0.24, -(JW_HALF_Y - 0.08) + 0.66 * 1.3)
            ang = 0.25 * (i - 2)
            mb.add_ico((xs, yc, zs), szs, subdiv=2, noise_amp=0.36,
                       seed=seed + 41 + i * 7, strata=0.15, freq=2.3,
                       top_clamp=top, clamp_x=JW_HALF_X - 0.05, clamp_y=JW_HALF_Y - 0.01,
                       rot=np.array([[math.cos(ang), -math.sin(ang), 0],
                                     [math.sin(ang), math.cos(ang), 0],
                                     [0, 0, 1.0]]))
        # back strata shelves
        for i, (xs, zs, szs) in enumerate([(-8.4, 1.9, (2.0, 0.68, 0.48)),
                                           (-2.6, 2.8, (1.75, 0.62, 0.44)),
                                           (4.6 - sx_off, 1.5, (2.1, 0.68, 0.50)),
                                           (9.6, 2.4, (1.6, 0.6, 0.44))]):
            yf = float(jw_face_y(np.array([xs]), np.array([zs]), 1, top, seed)[0])
            yc = max(yf - 0.24, (JW_HALF_Y - 0.08) - 0.66 * 1.3)
            mb.add_ico((xs, yc, zs), szs, subdiv=2, noise_amp=0.36,
                       seed=seed + 61 + i * 7, strata=0.2, freq=2.3,
                       top_clamp=top, clamp_x=JW_HALF_X - 0.05, clamp_y=JW_HALF_Y - 0.05)
        # base boulders at the waterline (front & back)
        for i, (xs, ys, zs, szs) in enumerate([(-8.2, -3.4, -0.9, (1.55, 1.15, 1.25)),
                                               (6.6, -3.2, -1.2, (1.35, 1.05, 1.15)),
                                               (-2.6, 3.4, -0.8, (1.5, 1.05, 1.1)),
                                               (8.8, 3.3, -1.3, (1.3, 1.0, 1.05))]):
            if variant == "b":
                xs += 0.8 if i % 2 == 0 else -0.6
            mb.add_ico((xs, ys, zs), szs, subdiv=2,
                       noise_amp=0.42, seed=seed + 71 + i * 3, strata=0.28, freq=2.0,
                       top_clamp=top, clamp_x=JW_HALF_X - 0.05, clamp_y=JW_HALF_Y - 0.02)

        # --- Rock_Glow veins (sparse, on the front/back faces) ----------------
        def ffront(x, z):
            y = float(jw_face_y(np.array([x]), np.array([z]), -1, top, seed)[0])
            return max(y - 0.10, -(JW_HALF_Y - 0.02))

        def fback(x, z):
            y = float(jw_face_y(np.array([x]), np.array([z]), 1, top, seed)[0])
            return min(y + 0.10, JW_HALF_Y - 0.02)

        main = [(-8.9 + sx_off, 0.0, 1.45), (-6.4, 0.0, 1.75), (-3.6, 0.0, 1.55),
                (-0.8, 0.0, 1.95), (2.1, 0.0, 1.70), (4.9, 0.0, 2.15),
                (7.4 - sx_off, 0.0, 1.95), (9.6, 0.0, 2.35)]
        add_vein(mb, main, face=ffront, radius=0.15, seed=seed + 101, densify=0.55, jitter=0.14,
                 clamp=((-12.9, -5.26, -5.9), (12.9, 5.26, top - 0.05)))
        for br, rad, sd in [([(-2.4, 0.0, 1.72), (-2.0, 0.0, 2.6), (-2.6, 0.0, 3.35), (-2.0, 0.0, 4.05)], 0.105, 3),
                            ([(3.9, 0.0, 2.0), (4.4, 0.0, 1.15), (3.8, 0.0, 0.35)], 0.095, 4),
                            ([(-6.4, 0.0, 1.75), (-6.9, 0.0, 2.55), (-6.3, 0.0, 3.15)], 0.09, 5)]:
            add_vein(mb, br, face=ffront, radius=rad, seed=seed + 110 + sd, densify=0.5,
                     jitter=0.12, clamp=((-12.9, -5.26, -5.9), (12.9, 5.26, top - 0.05)))
        add_vein(mb, [(-10.4 + sx_off, 0.0, 0.55), (-10.0 + sx_off, 0.0, 1.45), (-10.5 + sx_off, 0.0, 2.35),
                      (-10.1 + sx_off, 0.0, 3.05)], face=ffront, radius=0.10, seed=seed + 121,
                 densify=0.5, jitter=0.10, clamp=((-12.9, -5.26, -5.9), (12.9, 5.26, top - 0.05)))
        add_vein(mb, [(8.2, 0.0, 3.05), (9.0, 0.0, 3.55), (9.9, 0.0, 3.35), (10.7, 0.0, 3.8)],
                 face=ffront, radius=0.09, seed=seed + 123, densify=0.5, jitter=0.10,
                 clamp=((-12.9, -5.26, -5.9), (12.9, 5.26, top - 0.05)))
        backv = [(-7.6, 0.0, 1.25), (-4.6, 0.0, 1.8), (-1.5, 0.0, 1.55), (1.6, 0.0, 2.1),
                 (4.8 - sx_off, 0.0, 1.8), (8.2, 0.0, 2.45)]
        add_vein(mb, backv, face=fback, radius=0.14, seed=seed + 131, densify=0.55, jitter=0.14,
                 clamp=((-12.9, -5.26, -5.9), (12.9, 5.26, top - 0.05)))
        add_vein(mb, [(0.8, 0.0, 2.0), (1.3, 0.0, 2.9), (0.6, 0.0, 3.7)], face=fback, radius=0.09,
                 seed=seed + 133, densify=0.5, jitter=0.1,
                 clamp=((-12.9, -5.26, -5.9), (12.9, 5.26, top - 0.05)))
        for i, (xs, zs, ln, wd) in enumerate([(-1.2 + sx_off, 1.9, 0.85, 0.24),
                                              (4.6, 2.05, 0.72, 0.20),
                                              (-6.0, 1.7, 0.60, 0.17)]):
            yf = float(jw_face_y(np.array([xs]), np.array([zs]), -1, top, seed)[0])
            base = (xs, yf + 0.12, zs)
            tip = (xs + 0.16 * (i - 1), yf - 0.42, zs + ln)
            add_crystal_shard(mb, base, tip, width=wd, seed=seed + 150 + i,
                              clamp=((-12.9, -5.42, -5.9), (12.9, 5.42, top - 0.02)))
        return [{"name": "jump_wall_" + variant, "mb": mb, "file": "jump_wall_%s.glb" % variant,
                 "kind": "visual", "sharp": 34.0}]
    return build


def build_jump_wall_col(top, variant):
    def build():
        mb = MB()
        mb.add_box(-JW_HALF_X, JW_HALF_X, -JW_HALF_Y, JW_HALF_Y, JW_Z_BASE, top, "Rock_Strata")
        return [{"name": "jump_wall_%s_col" % variant, "mb": mb,
                 "file": "jump_wall_%s_col.glb" % variant, "kind": "col", "sharp": 30.0, "flat": True}]
    return build


@asset_builder("jump_wall_a")
def build_jump_wall_a():
    return build_jump_wall(5.0, 11, "a")() + build_jump_wall_col(5.0, "a")()


@asset_builder("jump_wall_b")
def build_jump_wall_b():
    return build_jump_wall(5.6, 29, "b")() + build_jump_wall_col(5.6, "b")()


EXPECTED["jump_wall_a"] = {
    "files": ["jump_wall_a.glb", "jump_wall_a_col.glb"],
    "kinds": {"jump_wall_a.glb": "visual", "jump_wall_a_col.glb": "col"},
    "allowed_mats": ["Rock_Strata", "Rock_Glow"],
    "required_mats": {"jump_wall_a.glb": ["Rock_Strata", "Rock_Glow"], "jump_wall_a_col.glb": ["Rock_Strata"]},
    "budget": {"jump_wall_a.glb": (3000, 23000), "jump_wall_a_col.glb": (12, 12)},
    "bbox": {"jump_wall_a.glb": {"x": (-13.0, 13.0), "y": (None, None), "z": (-6.0, 5.0)},
             "jump_wall_a_col.glb": {"x": (-13.0, 13.0), "y": (-5.5, 5.5), "z": (-6.0, 5.0)}},
}
EXPECTED["jump_wall_b"] = {
    "files": ["jump_wall_b.glb", "jump_wall_b_col.glb"],
    "kinds": {"jump_wall_b.glb": "visual", "jump_wall_b_col.glb": "col"},
    "allowed_mats": ["Rock_Strata", "Rock_Glow"],
    "required_mats": {"jump_wall_b.glb": ["Rock_Strata", "Rock_Glow"], "jump_wall_b_col.glb": ["Rock_Strata"]},
    "budget": {"jump_wall_b.glb": (3000, 23000), "jump_wall_b_col.glb": (12, 12)},
    "bbox": {"jump_wall_b.glb": {"x": (-13.0, 13.0), "y": (None, None), "z": (-6.0, 5.6)},
             "jump_wall_b_col.glb": {"x": (-13.0, 13.0), "y": (-5.5, 5.5), "z": (-6.0, 5.6)}},
}


# ============================================================================
# GENERIC RIBBED ARCH SWEEP
# ============================================================================
def sweep_ribbed_arch(mb, boundary_fn, u_samples, tracks, cap_mat="City_Ceramic"):
    """Sweep a closed ribbed profile along an arch defined by an inner/outer
    boundary pair in XZ. tracks: [(c, y, mat_to_next)] from inner extreme
    (c=-1, y=0) via the front face to outer extreme (c=+1, y=0); the back face
    is mirrored automatically. c=-1/+1 are the exact inner/outer extremes."""
    T = len(tracks)
    front = [(c, y) for c, y, m in tracks]
    back = [(c, -y) for c, y, m in reversed(tracks[1:-1])]
    ring_tracks = front + back
    K = len(ring_tracks)
    mats = ([tracks[j][2] for j in range(T - 1)] + [tracks[T - 1][2]]
            + [tracks[T - 3 - k][2] for k in range(T - 3)] + [tracks[0][2]])
    assert len(mats) == K, (len(mats), K)
    rings = []
    for u in u_samples:
        inner, outer = boundary_fn(float(u))
        c2 = 0.5 * (inner + outer)
        d = outer - inner
        a = 0.5 * float(np.linalg.norm(d))
        R = d / max(2.0 * a, 1e-9)
        ring = np.zeros((K, 3), dtype=np.float64)
        for j, (c, y) in enumerate(ring_tracks):
            q = c * a
            ring[j] = (c2[0] + R[0] * q, y, c2[1] + R[1] * q)
        rings.append(ring)
    mb.add_loft(np.array(rings), cap_mat, closed_ring=True, cap_start=True, cap_end=True,
                mat_fn=lambda i, j: mats[j], cap_mat=cap_mat)


def arch_frame(boundary_fn, u):
    inner, outer = boundary_fn(float(u))
    c2 = 0.5 * (inner + outer)
    d = outer - inner
    a = 0.5 * float(np.linalg.norm(d))
    R = d / max(2.0 * a, 1e-9)
    return c2, R, a


# ============================================================================
# RIB_ARCH (Knochenbogen) -- outer 54 x 10 x 32 m, clear opening 36 x 26 m
# ============================================================================
RA_U_LEG = 0.36
RA_LEG_OUTER = [(-8.0, 26.30), (-4.0, 26.72), (0.0, 27.00), (5.0, 26.95),
                (11.0, 26.50), (17.0, 25.60), (22.0, 24.40), (26.0, 22.40)]
RA_INNER_HALF = 18.0
RA_CLEAR_H = 26.0
RA_APEX = 28.5
RA_OUTER_HALF = 27.0
RA_TOP = 32.0

# front face tracks: (c fraction of half-thickness, y, material of band to next)
RA_TRACKS = [
    (-1.000, 0.00, "City_Ceramic"),
    (-0.985, -1.45, "City_Ceramic"),
    (-0.945, -2.85, "City_Ceramic"),
    (-0.900, -3.80, "City_Emit"),
    (-0.855, -4.55, "City_Ceramic"),
    (-0.790, -4.86, "City_Ceramic"),
    (-0.675, -4.86, "City_Glass"),
    (-0.630, -4.62, "City_Glass"),
    (-0.430, -4.62, "City_Ceramic"),
    (-0.385, -4.80, "City_Ceramic"),
    (-0.325, -4.98, "City_Ceramic"),
    (-0.255, -5.00, "City_Emit"),
    (-0.185, -4.94, "City_Ceramic"),
    (-0.140, -4.74, "City_Glass"),
    (-0.100, -4.60, "City_Glass"),
    (0.080, -4.60, "City_Ceramic"),
    (0.120, -4.72, "City_Ceramic"),
    (0.180, -4.95, "City_Ceramic"),
    (0.230, -5.00, "City_Emit"),
    (0.310, -5.00, "City_Ceramic"),
    (0.370, -4.93, "City_Ceramic"),
    (0.410, -4.73, "City_Glass"),
    (0.450, -4.60, "City_Glass"),
    (0.630, -4.62, "City_Ceramic"),
    (0.675, -4.86, "City_Ceramic"),
    (0.790, -4.86, "City_Ceramic"),
    (0.855, -4.55, "City_Emit"),
    (0.900, -3.80, "City_Ceramic"),
    (0.945, -2.85, "City_Ceramic"),
    (0.985, -1.45, "City_Ceramic"),
    (1.000, 0.00, "City_Ceramic"),
]


def ra_leg_outer(z):
    return float(smooth_curve_arr(RA_LEG_OUTER, np.array([float(z)]))[0])


def ra_boundaries(u):
    if u <= RA_U_LEG:
        v = u / RA_U_LEG
        z = -8.0 + 34.0 * v
        return np.array([-RA_INNER_HALF, z]), np.array([-ra_leg_outer(z), z])
    if u >= 1.0 - RA_U_LEG:
        v = (1.0 - u) / RA_U_LEG
        z = -8.0 + 34.0 * v
        return np.array([RA_INNER_HALF, z]), np.array([ra_leg_outer(z), z])
    w = (u - 0.5) / (0.5 - RA_U_LEG)
    xi = RA_INNER_HALF * w
    zi = RA_CLEAR_H + (RA_APEX - RA_CLEAR_H) * (1.0 - abs(w) ** 0.72)
    sw = math.sin(w * PI / 2.0)
    cw = math.cos(w * PI / 2.0)
    xo = 22.4 * math.copysign(abs(sw) ** 0.82, w) if abs(w) > 1e-9 else 0.0
    zo = RA_CLEAR_H + 6.0 * (abs(cw) ** 0.62)
    return np.array([xi, zi]), np.array([xo, zo])


def ra_u_samples():
    zl = np.array([-8.0, -5.6, -3.3, -1.2, 0.0, 1.6, 4.0, 6.8, 9.8, 12.8, 15.8, 18.6, 21.4, 23.8, 25.4, 26.0])
    left = RA_U_LEG * (zl + 8.0) / 34.0
    left = left[:-1]
    w = np.linspace(-1.0, 1.0, 29)
    arch = 0.5 + w * (0.5 - RA_U_LEG)
    right = 1.0 - left[::-1]
    return np.concatenate([left, arch, right])


def ra_u_at_leg_z(z):
    return RA_U_LEG * (float(z) + 8.0) / 34.0


def ra_outer_z(x_abs):
    """Outer arch height at given |x| (0..22.4); None outside the arch."""
    if x_abs > 22.4:
        return None
    s = (x_abs / 22.4) ** (1.0 / 0.82)
    w = (2.0 / PI) * math.asin(min(max(s, 0.0), 1.0))
    return RA_CLEAR_H + 6.0 * (abs(math.cos(w * PI / 2.0)) ** 0.62)


def _arch_face_y_at(front_tracks, c):
    cs = [t[0] for t in front_tracks if -0.99 <= t[0] <= 0.99]
    ys = [t[1] for t in front_tracks if -0.99 <= t[0] <= 0.99]
    return float(np.interp(c, cs, ys))


def ra_add_knuckles(mb, u_list, c=-0.80, y_face=4.60):
    for u in u_list:
        c2, R, a = arch_frame(ra_boundaries, u)
        for sy in (-1.0, 1.0):
            q = c * a
            px = c2[0] + R[0] * q
            pz = c2[1] + R[1] * q
            r = 0.24 + 0.075 * a
            mb.add_ico((px, sy * y_face, pz), (r * 0.92, 0.34, r * 1.05), mat="City_Ceramic",
                       subdiv=1, noise_amp=0.12, seed=71 + int(u * 977) + int(sy * 7), strata=0.0,
                       freq=2.6, clamp_y=4.98)


def ra_add_transverse_ribs(mb):
    us = []
    for z in (6.8, 17.8):
        us.append(ra_u_at_leg_z(z))
        us.append(1.0 - ra_u_at_leg_z(z))
    for w in (-0.56, 0.0, 0.56):
        us.append(0.5 + w * (0.5 - RA_U_LEG))
    cs = np.linspace(-0.82, 0.82, 11)
    for u in us:
        c2, R, a = arch_frame(ra_boundaries, u)
        bumps = np.array([math.sin(PI * min(max((c + 0.82) / 1.64, 0.0), 1.0)) ** 0.45 for c in cs])
        rr = 0.10 + 0.46 * bumps
        ry = 0.07 + 0.20 * bumps
        for sy in (-1.0, 1.0):
            pts = []
            for ci, c in enumerate(cs):
                pts.append((c2[0] + R[0] * (c * a), sy * (5.0 - ry[ci]), c2[1] + R[1] * (c * a)))
            mb.add_tube(np.array(pts), np.stack([ry, rr], axis=1), sides=10, p=2.5,
                        mat="City_Ceramic", up=(0.0, 1.0, 0.0))


def ra_add_waterline_arcs(mb):
    for z_arc in (1.15,):
        for side_u in (ra_u_at_leg_z(z_arc), 1.0 - ra_u_at_leg_z(z_arc)):
            c2, R, a = arch_frame(ra_boundaries, side_u)
            for sy in (-1.0, 1.0):
                pts = []
                for c in np.linspace(-0.82, 0.82, 15):
                    yf = _arch_face_y_at(RA_TRACKS, float(c))
                    pts.append((c2[0] + R[0] * (c * a), sy * min(abs(yf) + 0.02, 4.90), c2[1] + R[1] * (c * a)))
                mb.add_tube(np.array(pts), 0.085, sides=6, mat="City_Emit", up=(0, 0, 1))


@asset_builder("rib_arch")
def build_rib_arch():
    mb = MB()
    sweep_ribbed_arch(mb, ra_boundaries, ra_u_samples(), RA_TRACKS)
    # --- knuckle beads along the inner opening rim (front & back) -----------
    leg_z = [2.0, 7.0, 12.0, 17.0, 22.0, 24.6]
    u_kn = [ra_u_at_leg_z(z) for z in leg_z] + [1.0 - ra_u_at_leg_z(z) for z in leg_z]
    w_arch = [-0.62, -0.44, -0.22, 0.0, 0.22, 0.44, 0.62]
    u_kn += [0.5 + w * (0.5 - RA_U_LEG) for w in w_arch]
    ra_add_knuckles(mb, u_kn)
    # --- crown "heart" gem + glowing ring on both faces ----------------------
    for sy in (-1.0, 1.0):
        mb.add_ico((0.0, sy * 4.68, 30.25), (1.48, 0.22, 1.38), mat="City_Glass", subdiv=2,
                   noise_amp=0.08, seed=901 + int(sy), strata=0.0, freq=2.0, clamp_y=4.99)
        ring = []
        for j in range(36):
            t = TAU * j / 36
            ring.append((2.05 * math.cos(t), sy * 4.82, 30.25 + 1.58 * math.sin(t)))
        mb.add_tube(np.array(ring), np.stack([np.full(36, 0.072), np.full(36, 0.072)], axis=1),
                    sides=6, mat="City_Emit", closed_path=True)
        # small side gems on the haunches (glass cabochons)
        for gx, gz, gr in [(9.2, 29.4, 0.72), (-9.2, 29.4, 0.72)]:
            mb.add_ico((gx, sy * 4.74, gz), (gr * 1.25, 0.24, gr), mat="City_Glass", subdiv=2,
                       noise_amp=0.08, seed=911 + int(gx) + int(sy * 3), strata=0.0,
                       freq=2.2, clamp_y=4.99)
    # --- vertebra pods along the crown ridge (outer spine) -------------------
    for xp, sz, sd in [(4.4, (1.35, 2.25, 0.60), 3), (-4.4, (1.35, 2.25, 0.60), 4),
                       (7.7, (1.25, 2.05, 0.55), 5), (-7.7, (1.25, 2.05, 0.55), 6),
                       (10.9, (1.10, 1.85, 0.52), 7), (-10.9, (1.10, 1.85, 0.52), 8),
                       (13.8, (0.95, 1.65, 0.50), 9), (-13.8, (0.95, 1.65, 0.50), 10)]:
        zo = ra_outer_z(abs(xp))
        mb.add_ico((xp, 0.0, zo - 0.10), sz, mat="City_Ceramic", subdiv=2, noise_amp=0.14,
                   seed=930 + sd, strata=0.0, freq=1.9,
                   clamp_box=((-26.9, -5.0, -8.0), (26.9, 5.0, 32.0)))
    # --- transverse "ribcage" bands crossing the front/back faces ------------
    ra_add_transverse_ribs(mb)
    # --- glowing waterline arcs across both legs ------------------------------
    ra_add_waterline_arcs(mb)
    # --- collision: only the two legs/flanks ----------------------------------
    col = MB()
    col.add_box(-27.0, -18.0, -5.0, 5.0, -8.0, 26.0, "City_Ceramic")
    col.add_box(18.0, 27.0, -5.0, 5.0, -8.0, 26.0, "City_Ceramic")
    return [
        {"name": "rib_arch", "mb": mb, "file": "rib_arch.glb", "kind": "visual", "sharp": 42.0},
        {"name": "rib_arch_col", "mb": col, "file": "rib_arch_col.glb", "kind": "col", "flat": True},
    ]


EXPECTED["rib_arch"] = {
    "files": ["rib_arch.glb", "rib_arch_col.glb"],
    "kinds": {"rib_arch.glb": "visual", "rib_arch_col.glb": "col"},
    "allowed_mats": ["City_Ceramic", "City_Glass", "City_Emit"],
    "required_mats": {"rib_arch.glb": ["City_Ceramic", "City_Glass", "City_Emit"],
                      "rib_arch_col.glb": ["City_Ceramic"]},
    "budget": {"rib_arch.glb": (12000, 40000), "rib_arch_col.glb": (12, 24)},
    "bbox": {"rib_arch.glb": {"x": (-27.0, 27.0), "y": (-5.0, 5.0), "z": (-8.0, 32.0)},
             "rib_arch_col.glb": {"x": (-27.0, 27.0), "y": (-5.0, 5.0), "z": (-8.0, 26.0)}},
}


def check_rib_arch(infos):
    vis = infos["rib_arch.glb"]
    col = infos["rib_arch_col.glb"]
    vp, vt = vis["_pos"], vis["_tris"]
    cp, ct = col["_pos"], col["_tris"]
    checks = []
    # 1) guaranteed free 36 x 26 m box through the full depth (visual + collision)
    rv = clearance_test(vp, vt, 18.0 - 0.002, 0.0 + 0.002, 26.0 - 0.002, None, "visual 36x26")
    rc = clearance_test(cp, ct, 18.0 - 0.002, 0.0 + 0.002, 26.0 - 0.002, None, "col 36x26")
    checks.append(_mk("clear_opening_36x26_visual", rv["clear"], "triangles inside 36x26 m clear box: %d" % rv["intersecting_triangles"]))
    checks.append(_mk("clear_opening_36x26_collision", rc["clear"], "triangles inside 36x26 m clear box: %d" % rc["intersecting_triangles"]))
    # 2) 30 m wide boats: 30 x 26 m corridor free
    rb = clearance_test(vp, vt, 15.0, 0.0, 26.0, None, "30 m boat")
    checks.append(_mk("boat_30m_corridor_free", rb["clear"], "triangles inside |x|<=15, z in [0,26]: %d" % rb["intersecting_triangles"]))
    # 3) opening dimensions measured from vertices near waterline (y=0 plane)
    mid = vp[np.abs(vp[:, 1]) < 0.6]
    mid_span = mid[(mid[:, 2] > 0.3) & (mid[:, 2] < 26.0)]
    half_w = float(np.abs(mid_span[:, 0]).min()) if len(mid_span) else float("nan")
    checks.append(_mk("clear_width_exact_36", abs(half_w - 18.0) < 0.02,
                      "min |x| of inner surfaces at mid-depth/waterline = %.4f m -> clear width %.3f m" % (half_w, 2 * half_w)))
    # inner ceiling height at the haunch and at centre
    near_haunch = vp[(np.abs(np.abs(vp[:, 0]) - 18.0) < 0.05) & (vp[:, 2] > 25.5)]
    z_haunch = float(near_haunch[:, 2].min()) if len(near_haunch) else float("nan")
    center_top = vp[np.abs(vp[:, 0]) < 0.35]
    z_apex = float(center_top[center_top[:, 2] > 20.0][:, 2].min()) if len(center_top) else float("nan")
    checks.append(_mk("clear_height_min_26", abs(z_haunch - 26.0) < 0.05,
                      "inner rim z at |x|=18: %.4f m; inner crown at x=0: %.4f m (>= 26.0)" % (z_haunch, z_apex)))
    # 4) collision only on the flanks
    col_min_absx = float(np.abs(cp[:, 0]).min())
    checks.append(_mk("collision_only_flanks", col_min_absx >= 18.0 - 1e-4,
                      "min |x| of collision geometry = %.3f m (no collision inside |x| < 18)" % col_min_absx))
    checks.append(_mk("collision_covers_legs", float(cp[:, 2].max()) >= 25.0 and float(cp[:, 2].min()) <= -7.9,
                      "collision legs z from %.2f to %.2f" % (cp[:, 2].min(), cp[:, 2].max())))
    # 5) outer dimensions
    checks.append(_mk("outer_span_54", abs(float(vp[:, 0].max() - vp[:, 0].min()) - 54.0) < 0.03,
                      "outer span = %.3f m" % (vp[:, 0].max() - vp[:, 0].min())))
    checks.append(_mk("outer_depth_10", abs(float(vp[:, 1].max() - vp[:, 1].min()) - 10.0) < 0.03,
                      "outer depth (Y) = %.3f m" % (vp[:, 1].max() - vp[:, 1].min())))
    checks.append(_mk("outer_height_32", abs(float(vp[:, 2].max()) - 32.0) < 0.03,
                      "top z = %.3f m; legs reach z = %.2f m" % (vp[:, 2].max(), vp[:, 2].min())))
    return {"checks": checks, "measurements": {
        "clear_width_m": round(2 * half_w, 3), "clear_height_min_m": round(z_haunch, 3),
        "crown_clearance_m": round(z_apex, 3), "outer_span_m": round(float(vp[:, 0].max() - vp[:, 0].min()), 3),
        "depth_m": round(float(vp[:, 1].max() - vp[:, 1].min()), 3),
        "height_m": round(float(vp[:, 2].max()), 3),
        "free_box": "36.0 x 26.0 m, full depth y in [-5, 5]",
        "clearance": {"36x26_visual": rv, "36x26_col": rc, "30m_boat": rb}}}


SPECIFIC_CHECKS["rib_arch"] = check_rib_arch


# ============================================================================
# DIVE_BARRIER (Tauchschwelle) -- 68 x 24 m rock bridge, opening below -9 m
# ============================================================================
DB_HX = 34.0
DB_HY = 12.0
DB_TOP = 22.0
DB_UNDER = -9.0
DB_BOTTOM = -38.0
DB_TUNNEL = 28.0
DB_SEED = 17
DB_CMAX = 11.70   # cliff/top half-depth; outer boulders & crags reach 11.99 for the 24 m bbox


def db_ds(x):
    return 1.0 - 0.14 * sstep(29.0, 34.0, abs(x))


def _db_ridge_raw(xs):
    xs = np.asarray(xs, dtype=np.float64)
    return (14.7 + 7.0 * np.exp(-((xs + 22.0) / 7.0) ** 2) + 6.5 * np.exp(-((xs - 20.5) / 7.8) ** 2)
            + 1.9 * np.exp(-((xs - 0.5) / 8.5) ** 2) + 1.2 * np.exp(-((xs + 31.0) / 4.5) ** 2)
            + 1.4 * np.exp(-((xs - 31.5) / 4.5) ** 2)
            + 0.55 * (1.1 * np.sin(xs * 0.47 + 0.4) + 0.7 * np.sin(xs * 1.03 + 1.7)))


_DB_FINE = np.linspace(-DB_HX, DB_HX, 1361)
_DB_PEAK_X = float(_DB_FINE[int(np.argmax(_db_ridge_raw(_DB_FINE)))])
_DB_SHIFT = DB_TOP - float(_db_ridge_raw(np.array([_DB_PEAK_X]))[0])


def db_ridge(x):
    return _db_ridge_raw(x) + _DB_SHIFT


def db_top_z(x, ys, seed=DB_SEED):
    T = float(db_ridge(x))
    ds = db_ds(x)
    ys_ = np.asarray(ys, dtype=np.float64)
    yn = np.clip(ys_ / (DB_CMAX * ds), -1.0, 1.0)
    shape = 1.0 - 0.30 * np.abs(yn) ** 2.6
    p = np.stack([np.full_like(ys_, x * 0.36 + 2.1), ys_ * 0.46 + 1.7, np.full_like(ys_, 4.2)], axis=-1)
    n1 = fbm3(p, seed, octaves=4, ridged=True)
    p2 = np.stack([np.full_like(ys_, x * 0.95 + 7.3), ys_ * 1.15 + 3.4, np.full_like(ys_, 8.8)], axis=-1)
    n2 = fbm3(p2, seed + 19, octaves=2)
    crag = 2.9 * (n1 - 0.55) + 1.1 * (n2 - 0.5) + 0.8 * np.sin(x * 1.27 + ys_ * 0.34 + 0.7)
    z = DB_UNDER + (T - DB_UNDER) * shape + crag * (1.0 - 0.78 * np.abs(yn) ** 3)
    return np.minimum(z, min(T, DB_TOP))


def db_cliff_y(x, z, z_edge, side, seed=DB_SEED):
    z = np.asarray(z, dtype=np.float64)
    t = np.clip((z - DB_UNDER) / max(float(z_edge) - DB_UNDER, 1e-6), 0.0, 1.0)
    ds = db_ds(x)
    base = DB_CMAX * ds * (0.80 + 0.20 * sstep_arr(0.15, 0.85, t))
    env = (1.0 - t) ** 0.75
    xa = np.full_like(t, x)
    p1 = np.stack([xa * 0.36 + 3.0 + side * 5.0, t * 2.6 + 1.3, z * 0.42 + 2.0], axis=-1)
    n1 = fbm3(p1, seed + (11 if side < 0 else 23), octaves=3)
    p2 = np.stack([xa * 0.95 + 7.0, z * 0.95 + 4.0, t * 2.4 + 0.5], axis=-1)
    n2 = fbm3(p2, seed + (31 if side < 0 else 43), octaves=2)
    ledge = np.sin(TAU * (2.7 * t + 0.12 * math.cos(x * 0.33) + 0.045 * x + (0.0 if side < 0 else 0.35)))
    inward = (1.10 * (n1 - 0.42) + 0.6 * (n2 - 0.5) + 0.7 * ledge * env) * env
    inward = np.clip(inward, 0.0, 2.3) * (1.0 - sstep_arr(0.9, 1.0, t))
    return side * np.maximum(base - inward, 3.0)


def db_ceil_z(x, y):
    y = np.asarray(y, dtype=np.float64)
    return DB_UNDER + 0.55 * (0.5 + 0.5 * np.sin(TAU * (y / 5.2 + 0.22 * math.sin(x * 0.23 + 0.6)))) * (0.55 + 0.45 * math.sin(x * 0.31 + 1.1) ** 2)


def db_ring(x, seed=DB_SEED):
    ds = db_ds(x)
    ys_top = np.linspace(-DB_CMAX * ds, DB_CMAX * ds, 25)
    zs_top = db_top_z(x, ys_top, seed)
    zef, zeb = float(zs_top[0]), float(zs_top[-1])
    ts = np.array([0.0, 0.07, 0.14, 0.21, 0.29, 0.37, 0.45, 0.53, 0.61, 0.69, 0.77, 0.85, 0.92, 0.97])
    zf = DB_UNDER + (zef - DB_UNDER) * ts
    yf = db_cliff_y(x, zf, zef, -1, seed)
    zb = DB_UNDER + (zeb - DB_UNDER) * ts
    yb = db_cliff_y(x, zb, zeb, 1, seed)
    envx = 1.0 - sstep(32.0, 34.0, abs(x))
    xf = np.clip(np.full_like(ts, x) + envx * 0.32 * np.sin(TAU * (ts * 2.1 + 0.3) + 1.0), -DB_HX, DB_HX)
    xb = np.clip(np.full_like(ts, x) + envx * 0.32 * np.sin(TAU * (ts * 2.1 + 0.3) + 2.3), -DB_HX, DB_HX)
    xt = np.clip(np.full_like(ys_top, x) + envx * 0.30 * np.sin(TAU * ((ys_top / (DB_CMAX * ds) + 1.0) * 1.7) + x * 0.21), -DB_HX, DB_HX)
    front = np.stack([xf, yf, zf], axis=-1)
    top = np.stack([xt, ys_top, zs_top], axis=-1)
    back = np.stack([xb, yb, zb], axis=-1)[::-1]
    ycf = np.linspace(yb[0] * 0.86, yf[0] * 0.86, 9)
    zc = db_ceil_z(x, ycf)
    ceil = np.stack([np.full_like(ycf, x), ycf, zc], axis=-1)
    return np.vstack([front, top, back, ceil])


def db_pillar_ring(z, sx, seed=DB_SEED):
    cxp = sx * 31.02
    K = 36
    hw = 2.95
    hd = 11.40 + 0.35 * math.sin(z * 0.35 + 1.0)
    p = 3.4
    ring = []
    for j in range(K):
        a = TAU * j / K
        ca, sa = math.cos(a), math.sin(a)
        qx = math.copysign(abs(ca) ** (2.0 / p), ca)
        qy = math.copysign(abs(sa) ** (2.0 / p), sa)
        n = fbm3(np.array([[z * 0.22 + 1.3, ca * 1.8 + 5.0, sa * 1.8 + 2.0]]),
                 seed + (0 if sx > 0 else 17), octaves=3)[0]
        n2 = fbm3(np.array([[z * 0.75 + 3.3, ca * 4.0, sa * 4.0]]), seed + 41, octaves=2)[0]
        ledge = math.sin(TAU * (z * 0.34 + 0.16 * ca + 0.08 * sa))
        k = 1.0 + 0.11 * (n - 0.5) + 0.05 * (n2 - 0.5) + 0.055 * ledge
        px = cxp + hw * qx * k
        py = hd * qy * k
        px = sx * min(max(abs(px), 28.07), 33.98)
        py = max(min(py, 11.9), -11.9)
        ring.append((px, py, z))
    return np.array(ring)


def db_face_front(x, z):
    """Approximate front cliff surface y at (x, z) for placing veins/shelves."""
    ds = db_ds(x)
    T = float(db_ridge(x))
    # top edge height estimate at y=-12*ds
    z_edge = float(db_top_z(x, np.array([-DB_CMAX * ds]), DB_SEED)[0])
    y = float(db_cliff_y(x, np.array([z]), z_edge, -1, DB_SEED)[0])
    return y


def db_face_back(x, z):
    ds = db_ds(x)
    z_edge = float(db_top_z(x, np.array([DB_CMAX * ds]), DB_SEED)[0])
    return float(db_cliff_y(x, np.array([z]), z_edge, 1, DB_SEED)[0])


def build_dive_barrier():
    def build():
        mb = MB()
        # --- main bridge body: loft along X -----------------------------------
        xs = np.linspace(-DB_HX, DB_HX, 109)
        xs = np.unique(np.concatenate([xs, [_DB_PEAK_X]]))
        rings = np.array([db_ring(float(x), DB_SEED) for x in xs])
        mb.add_loft(rings, "Rock_Strata", closed_ring=True, cap_start=True, cap_end=True)
        # --- two massive side abutments (|x| in [28.07, 34]) down to z=-38 ----
        zlev = np.linspace(DB_BOTTOM, 8.0, 24)
        for sx in (-1.0, 1.0):
            pr = np.array([db_pillar_ring(float(z), sx) for z in zlev])
            mb.add_loft(pr, "Rock_Strata", closed_ring=True, cap_start=True, cap_end=True)
        # --- jagged crags along the ridge -------------------------------------
        ridge_crags = [(-27.0, 0.6, 2.5, (2.7, 2.5, 2.6), 201), (-22.0, -1.0, 2.7, (3.1, 2.7, 3.0), 202),
                       (-17.3, 1.3, 2.2, (2.4, 2.3, 2.3), 203), (-12.0, -0.6, 2.0, (2.2, 2.6, 2.1), 204),
                       (-6.4, 1.0, 2.0, (2.5, 2.5, 2.2), 205), (0.5, -0.7, 2.2, (2.9, 2.6, 2.6), 206),
                       (6.6, 1.2, 2.0, (2.3, 2.4, 2.1), 207), (12.4, -0.8, 2.2, (2.6, 2.6, 2.4), 208),
                       (18.2, 0.9, 2.4, (2.9, 2.7, 2.9), 209), (22.3, -0.9, 2.6, (3.1, 2.7, 3.1), 210),
                       (27.0, 0.6, 2.2, (2.6, 2.5, 2.5), 211), (31.6, 0.0, 2.4, (2.6, 2.5, 2.6), 212),
                       (-31.2, -0.4, 2.0, (2.3, 2.4, 2.2), 213), (15.3, 1.8, 1.9, (2.0, 1.9, 1.9), 214),
                       (-19.5, -1.8, 2.0, (2.0, 1.9, 1.9), 215), (-24.6, 1.6, 2.4, (2.2, 2.0, 2.8), 216),
                       (-14.8, -1.4, 2.0, (1.9, 1.8, 2.0), 217), (-1.6, 1.4, 1.9, (2.0, 2.0, 2.0), 218),
                       (9.6, -1.2, 2.0, (2.1, 2.0, 2.2), 219), (20.2, 1.5, 2.3, (2.2, 2.0, 2.8), 221),
                       (25.4, -1.3, 2.0, (2.0, 1.9, 2.2), 222), (33.2, 0.2, 2.0, (2.0, 2.1, 2.3), 223),
                       (-33.2, -0.2, 2.0, (2.0, 2.1, 2.3), 224)]
        for (xc, yc, dz, sz, sd) in ridge_crags:
            Tc = float(db_ridge(xc))
            mb.add_ico((xc, yc, Tc - dz), sz, subdiv=2, noise_amp=0.48, seed=sd,
                       strata=0.34, freq=1.6, clamp_box=((-33.9, -11.9, -8.5), (33.9, 11.9, 22.0)))
        # add a guaranteed 22.0 m peak cap on the peak ridge (flat-clamped rock top)
        Tp = float(db_ridge(_DB_PEAK_X))
        mb.add_ico((_DB_PEAK_X, 0.4, Tp - 0.8), (2.9, 2.7, 2.6), subdiv=2, noise_amp=0.45,
                   seed=220, strata=0.3, freq=1.7,
                   clamp_box=((-33.9, -11.9, -8.5), (33.9, 11.9, 22.0)))
        # --- front cliff strata shelves / outcrops ----------------------------
        shelves = [(-29.0, 1.2, (2.2, 0.62, 0.55)), (-25.0, 4.6, (2.6, 0.66, 0.62)),
                   (-19.5, 8.2, (2.5, 0.6, 0.58)), (-14.0, 3.0, (2.4, 0.68, 0.6)),
                   (-8.0, 7.0, (2.8, 0.62, 0.58)), (-2.5, 2.2, (2.5, 0.66, 0.55)),
                   (3.5, 6.2, (2.6, 0.62, 0.6)), (9.0, 2.4, (2.7, 0.68, 0.6)),
                   (14.5, 7.6, (2.4, 0.6, 0.55)), (20.5, 4.2, (2.7, 0.66, 0.62)),
                   (25.5, 8.6, (2.5, 0.62, 0.58)), (29.5, 2.0, (2.0, 0.6, 0.55))]
        for i, (xc, zc, sz) in enumerate(shelves):
            yf = db_face_front(xc, zc)
            yc = min(yf + 0.30, -DB_CMAX + 0.80)
            ang = 0.16 * math.sin(i * 1.7)
            mb.add_ico((xc, yc, zc), sz, subdiv=2, noise_amp=0.4, seed=230 + i * 7,
                       strata=0.24, freq=1.9, rot=np.array([[math.cos(ang), -math.sin(ang), 0],
                                                            [math.sin(ang), math.cos(ang), 0],
                                                            [0, 0, 1.0]]),
                       clamp_box=((-33.9, -11.99, -8.5), (33.9, 11.99, 22.0)))
        # --- back cliff shelves ------------------------------------------------
        for i, (xc, zc, sz) in enumerate([(-28.0, 3.2, (2.5, 0.62, 0.6)), (-21.0, 7.4, (2.4, 0.6, 0.55)),
                                          (-13.0, 2.4, (2.6, 0.66, 0.58)), (-5.5, 6.0, (2.5, 0.62, 0.55)),
                                          (2.5, 3.0, (2.6, 0.64, 0.58)), (10.0, 7.2, (2.5, 0.6, 0.55)),
                                          (17.5, 3.4, (2.6, 0.64, 0.58)), (24.5, 7.6, (2.4, 0.6, 0.55)),
                                          (30.0, 2.2, (2.0, 0.6, 0.55))]):
            yf = db_face_back(xc, zc)
            yc = max(yf - 0.30, DB_CMAX - 0.80)
            mb.add_ico((xc, yc, zc), sz, subdiv=2, noise_amp=0.4, seed=290 + i * 7,
                       strata=0.24, freq=1.9,
                       clamp_box=((-33.9, -11.99, -8.5), (33.9, 11.99, 22.0)))
        # --- boulders at the waterline (front foot) & mouth tusks -------------
        for i, (xc, yc, zc, sz) in enumerate([(-24.0, -10.0, 0.2, (2.4, 1.45, 1.8)),
                                              (-15.0, -10.3, -0.2, (2.1, 1.35, 1.6)),
                                              (-4.0, -10.2, 0.1, (2.5, 1.45, 1.9)),
                                              (6.5, -10.1, -0.3, (2.2, 1.4, 1.7)),
                                              (16.0, -10.3, 0.2, (2.3, 1.4, 1.8)),
                                              (26.0, -10.2, 0.0, (2.1, 1.4, 1.7))]):
            mb.add_ico((xc, yc, zc), sz, subdiv=2, noise_amp=0.46, seed=310 + i * 5,
                       strata=0.32, freq=1.8, clamp_box=((-33.9, -11.99, -8.5), (33.9, 11.99, 22.0)))
        # tusks framing the tunnel mouth on the abutments
        for sx in (-1.0, 1.0):
            for i, (xc, yc, zc, sz) in enumerate([(29.2, -10.3, 1.4, (1.75, 1.9, 2.9)),
                                                  (31.0, 9.8, 0.6, (1.7, 1.8, 2.4)),
                                                  (30.2, -8.5, -5.2, (1.9, 2.2, 2.8))]):
                mb.add_ico((sx * xc, yc, zc), sz, subdiv=2, noise_amp=0.44,
                           seed=340 + i * 5 + (0 if sx > 0 else 20), strata=0.3, freq=1.8,
                           clamp_box=((28.07 if sx > 0 else -33.9, -11.94, -8.5),
                                      (33.9 if sx > 0 else -28.07, 11.94, 22.0)))
        # abutment crags below the waterline (always |x| >= 28.07)
        for sx in (-1.0, 1.0):
            for i, (xc, yc, zc, sz) in enumerate([(31.4, -9.6, -14.5, (2.0, 2.4, 3.8)),
                                                  (32.0, 9.4, -22.0, (1.8, 2.4, 3.8)),
                                                  (30.8, -3.0, -29.5, (2.0, 3.0, 4.0)),
                                                  (32.4, 3.5, -12.0, (1.6, 2.6, 3.2))]):
                mb.add_ico((sx * xc, yc, zc), sz, subdiv=2, noise_amp=0.44,
                           seed=370 + i * 5 + (0 if sx > 0 else 20), strata=0.32, freq=1.6,
                           clamp_box=((28.07 if sx > 0 else -33.9, -11.94, -37.9),
                                      (33.9 if sx > 0 else -28.07, 11.94, 22.0)))
        # --- Rock_Glow veins ---------------------------------------------------
        def ffront(x, z):
            return -11.84

        def fback(x, z):
            return 11.84

        cl = ((-33.8, -11.845, -8.2), (33.8, 11.845, 21.9))
        # big front fissure across the bridge face
        add_vein(mb, [(-27.5, 0, 5.6), (-23.5, 0, 6.6), (-19.0, 0, 6.0), (-14.5, 0, 7.4),
                      (-9.5, 0, 6.8), (-4.5, 0, 7.9), (0.5, 0, 7.2), (5.5, 0, 8.4),
                      (10.5, 0, 7.8), (15.5, 0, 8.7), (20.5, 0, 7.9), (25.5, 0, 8.6),
                      (29.5, 0, 7.4)], face=ffront, radius=0.23, seed=401, densify=0.7, jitter=0.2,
                 clamp=cl)
        # branches front
        add_vein(mb, [(-19.0, 0, 6.0), (-18.0, 0, 8.4), (-19.2, 0, 10.2)], face=ffront, radius=0.105,
                 seed=402, densify=0.6, jitter=0.16, clamp=cl)
        add_vein(mb, [(-4.5, 0, 7.9), (-5.0, 0, 5.6), (-3.8, 0, 3.8), (-4.6, 0, 2.6)], face=ffront,
                 radius=0.15, seed=403, densify=0.6, jitter=0.16, clamp=cl)
        add_vein(mb, [(10.5, 0, 7.8), (11.2, 0, 5.8), (10.2, 0, 4.2), (11.0, 0, 3.1)], face=ffront,
                 radius=0.14, seed=404, densify=0.6, jitter=0.16, clamp=cl)
        add_vein(mb, [(20.5, 0, 7.9), (21.5, 0, 9.8), (20.2, 0, 11.2)], face=ffront, radius=0.10,
                 seed=405, densify=0.6, jitter=0.14, clamp=cl)
        add_vein(mb, [(-29.2, 0, 2.4), (-27.8, 0, 3.8), (-28.8, 0, 5.2)], face=ffront, radius=0.10,
                 seed=406, densify=0.6, jitter=0.14, clamp=cl)
        # back fissure
        add_vein(mb, [(-24.5, 0, 5.8), (-18.5, 0, 6.9), (-12.0, 0, 6.1), (-6.0, 0, 7.6),
                      (0.5, 0, 7.0), (7.0, 0, 8.1), (13.5, 0, 7.3), (20.0, 0, 8.2),
                      (26.0, 0, 7.6)], face=fback, radius=0.10, seed=411, densify=0.7, jitter=0.16,
                 clamp=cl)
        add_vein(mb, [(-12.0, 0, 6.1), (-11.2, 0, 8.6), (-12.4, 0, 10.3)], face=fback, radius=0.10,
                 seed=412, densify=0.6, jitter=0.16, clamp=cl)
        add_vein(mb, [(7.0, 0, 8.1), (7.8, 0, 5.6), (6.8, 0, 4.0)], face=fback, radius=0.10,
                 seed=413, densify=0.6, jitter=0.16, clamp=cl)

        # tunnel-mouth & ceiling veins (inside the clear opening, z >= -9)
        def fceil(x, y):
            return max(float(db_ceil_z(x, np.array([y]))[0]) - 0.08, -8.80)

        # ceiling vein along the tunnel vault (visible when diving under)
        ceil_pts = []
        for xv, yv in [(-14.0, -6.0), (-9.5, -3.2), (-5.0, -5.2), (-0.5, -2.0), (4.0, -4.6),
                       (8.5, -1.8), (13.0, -4.4), (17.0, -2.6)]:
            ceil_pts.append((xv, yv, fceil(xv, yv)))
        mb.add_tube(np.array(ceil_pts), 0.16, sides=6, mat="Rock_Glow", up=(0, 0, 1))
        ceil_pts2 = []
        for xv, yv in [(-11.0, 4.4), (-6.0, 2.2), (-1.0, 4.8), (4.0, 2.4), (9.0, 4.8), (14.0, 2.6)]:
            ceil_pts2.append((xv, yv, fceil(xv, yv)))
        mb.add_tube(np.array(ceil_pts2), 0.14, sides=6, mat="Rock_Glow", up=(0, 0, 1))
        # vertical glowing veins on the abutment inner faces (tunnel walls)
        for sx in (-1.0, 1.0):
            for i, (yv0, yv1, z0, z1) in enumerate([(-5.0, -1.0, -26.0, -12.5), (2.5, 4.5, -30.0, -15.0)]):
                pts = []
                for k in range(9):
                    tt = k / 8.0
                    zz = z0 + (z1 - z0) * tt
                    yy = yv0 + (yv1 - yv0) * tt + 0.5 * math.sin(tt * 7.0 + i)
                    pts.append((sx * 28.36, yy, zz))
                mb.add_tube(np.array(pts), 0.17, sides=6, mat="Rock_Glow", up=(0, 1, 0))
        # glowing crystal shards in the big front fissure
        for i, (xc, zc, ln, wd) in enumerate([(-14.6, 7.3, 1.5, 0.42), (-4.6, 7.8, 1.3, 0.38),
                                              (10.6, 7.8, 1.4, 0.4), (20.6, 7.9, 1.3, 0.36)]):
            base = (xc, -11.50, zc)
            tip = (xc + 0.25 * (i - 1.5), -11.95, zc + ln)
            add_crystal_shard(mb, base, tip, width=wd, seed=450 + i,
                              clamp=((-33.8, -11.99, -8.5), (33.8, 11.99, 21.9)))
        return [{"name": "dive_barrier", "mb": mb, "file": "dive_barrier.glb", "kind": "visual",
                 "sharp": 34.0}]
    return build


def build_dive_barrier_col():
    mb = MB()
    xs = np.linspace(-DB_HX, DB_HX, 681)
    T = db_ridge(xs)
    base_top = math.floor((float(T.min()) - 0.6) * 10.0) / 10.0
    mb.add_box(-DB_HX, DB_HX, -DB_HY, DB_HY, DB_UNDER, base_top, "Rock_Strata")
    ranges = [(-25.0, -18.0, 20.0), (-31.5, -25.0, 18.0), (-18.0, -14.0, 16.5),
              (15.0, 19.0, 19.0), (19.0, 24.0, 19.5), (24.0, 28.5, 18.0)]
    for (x0, x1, cap) in ranges:
        sel = T[(xs >= x0) & (xs <= x1)]
        top = min(float(sel.min()) - 0.7, cap)
        top = math.floor(top * 10.0) / 10.0
        if top > base_top + 0.15:
            mb.add_box(x0, x1, -DB_HY, DB_HY, base_top, top, "Rock_Strata")
    for sx in (-1.0, 1.0):
        x0, x1 = sorted((sx * DB_TUNNEL, sx * DB_HX))
        mb.add_box(x0, x1, -DB_HY, DB_HY, DB_BOTTOM, DB_UNDER, "Rock_Strata")
    return [{"name": "dive_barrier_col", "mb": mb, "file": "dive_barrier_col.glb",
             "kind": "col", "flat": True}]


@asset_builder("dive_barrier")
def build_dive_barrier_asset():
    return build_dive_barrier()() + build_dive_barrier_col()


EXPECTED["dive_barrier"] = {
    "files": ["dive_barrier.glb", "dive_barrier_col.glb"],
    "kinds": {"dive_barrier.glb": "visual", "dive_barrier_col.glb": "col"},
    "allowed_mats": ["Rock_Strata", "Rock_Glow"],
    "required_mats": {"dive_barrier.glb": ["Rock_Strata", "Rock_Glow"],
                      "dive_barrier_col.glb": ["Rock_Strata"]},
    "budget": {"dive_barrier.glb": (12000, 45000), "dive_barrier_col.glb": (12, 200)},
    "bbox": {"dive_barrier.glb": {"x": (-34.0, 34.0), "y": (-12.0, 12.0), "z": (-38.0, 22.0)},
             "dive_barrier_col.glb": {"x": (-34.0, 34.0), "y": (-12.0, 12.0), "z": (-38.0, None)}},
}


def check_dive_barrier(infos):
    vis = infos["dive_barrier.glb"]
    col = infos["dive_barrier_col.glb"]
    vp, vt = vis["_pos"], vis["_tris"]
    cp, ct = col["_pos"], col["_tris"]
    checks = []
    # tunnel clear volume: |x| < 28, z < -10 (per spec) and stronger: z < -9.0
    rv10 = clearance_test(vp, vt, 28.0 - 0.01, -60.0, -10.0, 12.0, "visual z<-10")
    rc10 = clearance_test(cp, ct, 28.0 - 0.01, -60.0, -10.0, 12.0, "col z<-10")
    rv9 = clearance_test(vp, vt, 28.0 - 0.01, -60.0, -9.001, 12.0, "visual z<-9")
    rc9 = clearance_test(cp, ct, 28.0 - 0.01, -60.0, -9.001, 12.0, "col z<-9")
    checks.append(_mk("tunnel_clear_below_-10_visual", rv10["clear"],
                      "tris with |x|<28 and z<-10: %d" % rv10["intersecting_triangles"]))
    checks.append(_mk("tunnel_clear_below_-10_col", rc10["clear"],
                      "tris with |x|<28 and z<-10: %d" % rc10["intersecting_triangles"]))
    checks.append(_mk("tunnel_clear_below_-9_visual", rv9["clear"],
                      "tris with |x|<28 and z<-9.0: %d" % rv9["intersecting_triangles"]))
    checks.append(_mk("tunnel_clear_below_-9_col", rc9["clear"],
                      "tris with |x|<28 and z<-9.0: %d" % rc9["intersecting_triangles"]))
    # gate clearance at y=-18: 16 m wide, 9 m tall (z -22.5 .. -13.5)
    rg = clearance_test(vp, vt, 8.0, -22.5, -13.5, 12.0, "gate G4")
    checks.append(_mk("underwater_gate_volume_free", rg["clear"],
                      "tris inside |x|<=8, z in [-22.5,-13.5]: %d" % rg["intersecting_triangles"]))
    # side supports only at |x| >= 28 (all geometry below z=-9.0)
    below_v = vp[vp[:, 2] < -9.0 - 0.02]
    below_c = cp[cp[:, 2] < -9.0 - 0.02]
    checks.append(_mk("supports_only_at_absx_ge_28_visual", len(below_v) > 0 and float(np.abs(below_v[:, 0]).min()) >= 28.0 - 1e-4,
                      "min |x| below z=-9 in visual = %.3f m (z min %.2f)" % (float(np.abs(below_v[:, 0]).min()), vp[:, 2].min())))
    checks.append(_mk("supports_only_at_absx_ge_28_col", len(below_c) > 0 and float(np.abs(below_c[:, 0]).min()) >= 28.0 - 1e-4,
                      "min |x| below z=-9 in col = %.3f m" % float(np.abs(below_c[:, 0]).min())))
    # deck / underside heights
    above_v = vp[(np.abs(vp[:, 0]) < 27.9) & (vp[:, 1] > -11.9) & (vp[:, 1] < 11.9)]
    checks.append(_mk("underside_min_z_ge_-9.1", float(above_v[:, 2].min()) >= -9.1,
                      "lowest rock under the span (|x|<27.9) = %.3f m (collision deck at -9.0)" % float(above_v[:, 2].min())))
    checks.append(_mk("visual_top_22", abs(float(vp[:, 2].max()) - 22.0) < 0.02,
                      "visual top z = %.4f m" % vp[:, 2].max()))
    checks.append(_mk("col_top_conservative", float(cp[:, 2].max()) <= 22.0 and float(cp[:, 2].max()) >= 16.5,
                      "col top z = %.2f m (visual top 22.0 m)" % cp[:, 2].max()))
    col_deck = cp[cp[:, 2] > -10.0]
    checks.append(_mk("col_underside_-9", abs(float(col_deck[:, 2].min()) + 9.0) < 1e-4,
                      "col deck underside z = %.2f m; col top z = %.2f m" % (float(col_deck[:, 2].min()), float(cp[:, 2].max()))))
    checks.append(_mk("pillars_reach_seabed", float(vp[:, 2].min()) <= -37.5 and float(cp[:, 2].min()) <= -37.5,
                      "visual zmin = %.2f m, col zmin = %.2f m" % (vp[:, 2].min(), cp[:, 2].min())))
    checks.append(_mk("width_68_depth_24", abs(float(vp[:, 0].max() - vp[:, 0].min()) - 68.0) < 0.03
                      and abs(float(vp[:, 1].max() - vp[:, 1].min()) - 24.0) < 0.03,
                      "visual X %.2f..%.2f (%.2f m), Y %.2f..%.2f (%.2f m)" % (
                          vp[:, 0].min(), vp[:, 0].max(), vp[:, 0].max() - vp[:, 0].min(),
                          vp[:, 1].min(), vp[:, 1].max(), vp[:, 1].max() - vp[:, 1].min())))
    return {"checks": checks, "measurements": {
        "tunnel_width_m": 56.0, "underside_z_m": -9.0, "top_z_m": 22.0,
        "pillars": "two abutments at |x| in [28.07, 34.0], z down to -38.0",
        "clearance": {"below_-10_visual": rv10, "below_-10_col": rc10,
                      "below_-9_visual": rv9, "below_-9_col": rc9, "gate_G4": rg}}}


SPECIFIC_CHECKS["dive_barrier"] = check_dive_barrier

# ============================================================================
# LIR ARCHITECTURE KIT (ribbed ceramic spires, glass sails, root claws, buds)
# ============================================================================
class SpireSpec:
    def __init__(self, H=100.0, n=6, phase=0.0, twist=0.8, R0=5.5, B=2.6,
                 a_base=0.95, a_tip=0.10, b_base=1.40, b_tip=0.14,
                 base=(0.0, 0.0, 0.0), lean=(0.0, 0.0), lean_pow=1.7,
                 wobble=0.035, core_r=1.6, center_fn=None, R_fn=None):
        self.H = H; self.n = n; self.phase = phase; self.twist = twist
        self.R0 = R0; self.B = B; self.a_base = a_base; self.a_tip = a_tip
        self.b_base = b_base; self.b_tip = b_tip; self.base = base
        self.lean = lean; self.lean_pow = lean_pow; self.wobble = wobble
        self.core_r = core_r; self.center_fn = center_fn; self.R_fn = R_fn

    def center(self, t):
        t = np.asarray(t, dtype=np.float64)
        if self.center_fn is not None:
            return np.asarray(self.center_fn(t), dtype=np.float64)
        cz = self.base[2] + self.H * t
        return np.stack([self.base[0] + self.lean[0] * t ** self.lean_pow,
                         self.base[1] + self.lean[1] * t ** self.lean_pow, cz], axis=-1)

    def R(self, t):
        t = np.asarray(t, dtype=np.float64)
        if self.R_fn is not None:
            return np.asarray(self.R_fn(t), dtype=np.float64)
        return self.R0 * (1.0 - t) ** 0.85 + self.B * np.sin(PI * np.clip(t, 0.0, 1.0)) ** 1.1 * (1.0 - t) ** 0.3

    def theta(self, t, k):
        t = np.asarray(t, dtype=np.float64)
        return (self.phase + TAU * k / self.n + self.twist * t ** 1.2
                + self.wobble * np.sin(TAU * (1.3 * t + k / self.n)))

    def rib_a(self, t):
        t = np.asarray(t, dtype=np.float64)
        return self.a_tip + self.a_base * (1.0 - t) ** 1.35

    def rib_b(self, t):
        t = np.asarray(t, dtype=np.float64)
        return self.b_tip + self.b_base * (1.0 - t) ** 1.2


def _sp_center(spec, t):
    return np.asarray(spec.center(np.array([float(t)])), dtype=np.float64)[0]


def add_lir_spire(mb, spec, tiers=((0.10, 0.31), (0.345, 0.55), (0.585, 0.78)),
                  collars=(0.325, 0.56), glass_bulge=0.42, glass_shell=0.32,
                  rib_sides=12, rib_segs=40, nu=9, nv=5, seam_t=(0.035, 0.965),
                  seam_r=0.085, core_t=(0.07, 0.80), tip_t=(0.60, 0.92),
                  base_ring=True, mat_rib="City_Ceramic", mat_glass="City_Glass",
                  mat_emit="City_Emit", collar_r=0.34, collar_v=0.62, collar_amp=0.30,
                  tier_top_emit=True, seam_len=28, collar_off=0.42, emit_r_off=0.24,
                  seam_off=0.0):
    n = spec.n
    t = np.linspace(0.0, 1.0, rib_segs + 1)
    R = spec.R(t); aa = spec.rib_a(t); bb = spec.rib_b(t)
    C = spec.center(t)
    for k in range(n):
        th = spec.theta(t, k)
        rad = np.stack([np.cos(th), np.sin(th), np.zeros_like(th)], axis=-1)
        P = C + rad * R[:, None]
        mb.add_rib(P, rad, aa, bb, sides=rib_sides, mat=mat_rib, p=2.25)
        ts = np.linspace(seam_t[0], seam_t[1], seam_len)
        Cs = spec.center(ts); ths = spec.theta(ts, k)
        rads = np.stack([np.cos(ths), np.sin(ths), np.zeros_like(ths)], axis=-1)
        Sp = Cs + rads * (spec.R(ts) + spec.rib_a(ts) + seam_off)[:, None]
        mb.add_tube(Sp, seam_r, sides=6, mat=mat_emit, up=(0, 0, 1))
    # glass sails between adjacent ribs
    for k in range(n):
        for (t0, t1) in tiers:
            uu = np.linspace(0.0, 1.0, nu); vv = np.linspace(0.0, 1.0, nv)
            grid = np.zeros((nu, nv, 3)); od = np.zeros((nu, nv, 3))
            for iu, u in enumerate(uu):
                tt = t0 + (t1 - t0) * u
                Cc = _sp_center(spec, tt)
                Rr = float(spec.R(np.array([tt]))[0])
                th0 = float(spec.theta(np.array([tt]), k)[0])
                for iv, v in enumerate(vv):
                    th = th0 + v * TAU / n
                    rd = np.array([math.cos(th), math.sin(th), 0.0])
                    Rg = Rr + 0.10 + glass_bulge * math.sin(PI * v) * (0.35 + 0.65 * math.sin(PI * u) ** 0.55)
                    grid[iu, iv] = Cc + rd * Rg
                    od[iu, iv] = rd
            mb.add_shell(grid, glass_shell, mat_glass, offset_dir=od, rim_mat=mat_rib)
            if tier_top_emit:
                epts = []
                Cc = _sp_center(spec, t1)
                Rr = float(spec.R(np.array([t1]))[0])
                th0 = float(spec.theta(np.array([t1]), k)[0])
                for v in np.linspace(0.04, 0.96, 7):
                    th = th0 + v * TAU / n
                    epts.append(Cc + np.array([math.cos(th), math.sin(th), 0.0]) * (Rr + emit_r_off))
                mb.add_tube(np.array(epts), 0.050, sides=5, mat=mat_emit, up=(0, 0, 1))
    # ceramic collars wrapping the rib crown
    for tc in collars:
        Cc = _sp_center(spec, tc)
        Rr = float(spec.R(np.array([tc]))[0])
        th0 = float(spec.theta(np.array([tc]), 0)[0])
        segs = 44
        ring = []
        for j in range(segs):
            ang = TAU * j / segs
            rr = Rr + collar_off + collar_amp * math.cos(n * (ang - th0))
            ring.append(Cc + np.array([rr * math.cos(ang), rr * math.sin(ang), 0.0]))
        mb.add_tube(np.array(ring), np.stack([np.full(segs, collar_v), np.full(segs, collar_r)], axis=1),
                    sides=8, mat=mat_rib, closed_path=True, up=(0, 0, 1))
    # crystal core + glowing heart needle in the open crown
    if core_t is not None:
        ts = np.linspace(core_t[0], core_t[1], 14)
        Cp = spec.center(ts)
        u = (ts - core_t[0]) / max(core_t[1] - core_t[0], 1e-6)
        rr = spec.core_r * (1.0 - 0.72 * u) ** 0.9 + 0.10
        mb.add_tube(Cp, rr, sides=8, mat=mat_glass, up=(0, 0, 1), p=1.5)
    if tip_t is not None:
        ts = np.linspace(tip_t[0], tip_t[1], 10)
        Cp = spec.center(ts)
        u = (ts - tip_t[0]) / max(tip_t[1] - tip_t[0], 1e-6)
        rr = 0.42 * (1.0 - u) ** 0.8 + 0.04
        mb.add_tube(Cp, rr, sides=8, mat=mat_emit, up=(0, 0, 1))
    if base_ring:
        Cc = _sp_center(spec, 0.012)
        Rr = float(spec.R(np.array([0.012]))[0]) + float(spec.rib_a(np.array([0.012]))[0]) + 0.45
        ring = [Cc + np.array([Rr * math.cos(TAU * j / 40), Rr * math.sin(TAU * j / 40), 0.0]) for j in range(40)]
        mb.add_tube(np.array(ring), 0.075, sides=6, mat=mat_emit, closed_path=True, up=(0, 0, 1))


def add_lir_root(mb, hx, hy, angles, r_join=6.2, z_join=24.0, z_join_var=5.0,
                 b_base=2.0, a_base=1.0, glass=True, glass_z0=1.2, glass_h=12.0,
                 glass_bulge=0.55, segs=22, sides=11, mat="City_Ceramic",
                 mat_emit="City_Emit", mat_glass="City_Glass", seed=0, seam=True,
                 max_gap=math.radians(70.0)):
    """Root claws flaring from the spire to the exact footprint half-extents
    (hx, hy) plus turquoise glass skirt panels between adjacent claws."""
    angles = sorted(float(a) for a in angles)
    feet = []
    th_s = np.linspace(0.0, TAU, 721)
    _p = 2.35
    _qn = np.sign(np.cos(th_s)) * np.abs(np.cos(th_s)) ** (2.0 / _p)
    _qb = np.sign(np.sin(th_s)) * np.abs(np.sin(th_s)) ** (2.0 / _p)
    for i, ang in enumerate(angles):
        ca, sa = abs(math.cos(ang)), abs(math.sin(ang))
        tang_x, tang_y = math.sin(ang), -math.cos(ang)
        Mx = float(np.max(ca * a_base * (_qn - 1.0) + tang_x * b_base * _qb))
        My = float(np.max(sa * a_base * (_qn - 1.0) + tang_y * b_base * _qb))
        r_lim_x = (hx - Mx) / ca if ca > 1e-6 else 1e9
        r_lim_y = (hy - My) / sa if sa > 1e-6 else 1e9
        r_foot = min(r_lim_x, r_lim_y)
        r0 = r_foot - a_base
        zj = z_join + z_join_var * math.sin(i * 2.1 + seed * 0.7)
        rad = np.array([math.cos(ang), math.sin(ang), 0.0])
        ctrl = np.array([[r0, 0.0], [r0, 0.8], [r0, 2.4],
                         [r0 + (r_join - r0) * 0.42, zj * 0.50],
                         [r0 + (r_join - r0) * 0.78, zj * 0.82],
                         [r_join, zj]])
        c2 = catmull_rom(ctrl, segs, dim=2)
        tt = np.linspace(0.0, 1.0, segs)
        rr = c2[:, 0]; zz = c2[:, 1]
        P = rad[None, :] * rr[:, None] + np.array([0.0, 0.0, 1.0])[None, :] * zz[:, None]
        aa = 0.38 + (a_base - 0.38) * (1 - tt) ** 1.35
        bb = 0.85 + (b_base - 0.85) * (1 - tt) ** 1.15
        mb.add_rib(P, np.broadcast_to(rad, P.shape), aa, bb, sides=sides, mat=mat, p=2.35)
        if seam:
            ts = np.linspace(0.04, 0.94, 20)
            pxs = np.interp(ts, tt, rr); pzs = np.interp(ts, tt, zz)
            asx = 0.38 + (a_base - 0.38) * (1 - ts) ** 1.35
            SP = rad[None, :] * (pxs + asx - 0.085)[:, None] + np.array([0.0, 0.0, 1.0])[None, :] * pzs[:, None]
            mb.add_tube(SP, 0.075, sides=6, mat=mat_emit, up=(0, 0, 1))
        feet.append((ang, r_foot))
    if glass and len(feet) >= 3:
        nu, nv = 8, 5
        for k in range(len(feet)):
            a0, rf0 = feet[k]
            a1, rf1 = feet[(k + 1) % len(feet)]
            if a1 < a0:
                a1 += TAU
            if a1 - a0 > max_gap:
                continue
            f0 = np.array([(rf0 - 1.3) * math.cos(a0), (rf0 - 1.3) * math.sin(a0), 0.0])
            f1 = np.array([(rf1 - 1.3) * math.cos(a1), (rf1 - 1.3) * math.sin(a1), 0.0])
            grid = np.zeros((nu, nv, 3)); od = np.zeros((nu, nv, 3))
            for iu, u in enumerate(np.linspace(0.0, 1.0, nu)):
                z = glass_z0 + glass_h * u
                sc = 1.0 - 0.40 * u
                for iv, v in enumerate(np.linspace(0.0, 1.0, nv)):
                    ang = a0 + (a1 - a0) * v
                    rd = np.array([math.cos(ang), math.sin(ang), 0.0])
                    base_p = (f0 * (1 - v) + f1 * v) * sc
                    bulge = glass_bulge * math.sin(PI * v) * (0.35 + 0.65 * math.sin(PI * u) ** 0.6)
                    grid[iu, iv] = base_p + rd * bulge + np.array([0.0, 0.0, z])
                    od[iu, iv] = rd
            mb.add_shell(grid, 0.32, mat_glass, offset_dir=od, rim_mat=mat)


def add_lir_bud(mb, cx, cy, base_r=4.6, belly=2.1, H=21.0, n=6, phase=0.3, twist=0.45,
                a_base=0.62, a_tip=0.07, b_base=0.85, b_tip=0.10, glass_bulge=0.35, seed=0):
    """Low ribbed glass pavilion / lotus bud."""
    def center(t):
        t = np.asarray(t, dtype=np.float64)
        return np.stack([np.full_like(t, cx), np.full_like(t, cy), H * t], axis=-1)

    def Rf(t):
        t = np.asarray(t, dtype=np.float64)
        return base_r * (1 - t) ** 0.9 + belly * np.sin(PI * np.clip(t, 0, 1)) ** 0.9 * (1 - t) ** 0.25

    spec = SpireSpec(H=H, n=n, phase=phase, twist=twist, a_base=a_base, a_tip=a_tip,
                     b_base=b_base, b_tip=b_tip, core_r=0.8, center_fn=center, R_fn=Rf, wobble=0.03)
    add_lir_spire(mb, spec, tiers=((0.06, 0.34), (0.37, 0.66)), collars=(0.355,),
                  glass_bulge=glass_bulge, rib_sides=9, rib_segs=21, nu=6, nv=4,
                  seam_t=(0.03, 0.97), seam_r=0.07, seam_len=16, core_t=None,
                  tip_t=(0.56, 0.93), base_ring=False, collar_r=0.26, collar_v=0.46,
                  collar_amp=0.24, tier_top_emit=True)
    mb.add_ico((cx, cy, H * 0.80), (0.86, 0.86, 1.15), mat="City_Glass", subdiv=2,
               noise_amp=0.10, seed=seed + 5, strata=0.0, freq=1.8)
    mb.add_ico((cx, cy, H * 0.83), (0.42, 0.42, 0.62), mat="City_Emit", subdiv=1,
               noise_amp=0.10, seed=seed + 6, strata=0.0, freq=2.0)


def add_glass_bridge(mb, sp_a, sp_b, z_c, half_h=2.2, bulge=0.45, thickness=0.30,
                     mat_glass="City_Glass", mat_rim="City_Ceramic"):
    """A glass web spanning between two braided spires at absolute height z_c."""
    nu, nv = 7, 7
    grid = np.zeros((nu, nv, 3)); od = np.zeros((nu, nv, 3))
    ca = _sp_center(sp_a, z_c / sp_a.H)
    cb = _sp_center(sp_b, z_c / sp_b.H)
    mid = 0.5 * (ca + cb)
    for iu, u in enumerate(np.linspace(0.0, 1.0, nu)):
        z = z_c - half_h + 2 * half_h * u
        A = _sp_center(sp_a, z / sp_a.H)
        B = _sp_center(sp_b, z / sp_b.H)
        for iv, v in enumerate(np.linspace(0.0, 1.0, nv)):
            p = A * (1 - v) + B * v
            d = p[:2] - mid[:2]
            nrm2 = np.linalg.norm(d)
            if nrm2 > 1e-6:
                d = d / nrm2
            else:
                d = np.array([1.0, 0.0])
            off = bulge * math.sin(PI * v) * math.sin(PI * u) ** 0.8
            grid[iu, iv] = (p[0] + d[0] * off, p[1] + d[1] * off, z)
            od[iu, iv] = (d[0], d[1], 0.0)
    mb.add_shell(grid, thickness, mat_glass, offset_dir=od, rim_mat=mat_rim)


# ============================================================================
# CITY_TOWER_A -- main Lir spire, 130 m high, footprint 24 x 24 m
# ============================================================================
@asset_builder("city_tower_a")
def build_city_tower_a():
    mb = MB()
    spec = SpireSpec(H=130.0, n=6, phase=0.30, twist=0.85, R0=5.05, B=3.35,
                     a_base=1.15, a_tip=0.08, b_base=1.75, b_tip=0.12,
                     wobble=0.045, core_r=1.95)
    add_lir_spire(mb, spec, tiers=((0.10, 0.31), (0.345, 0.55), (0.585, 0.78)),
                  collars=(0.325, 0.565), glass_bulge=0.42, rib_sides=12, rib_segs=44,
                  nu=9, nv=5, seam_r=0.09, core_t=(0.07, 0.80), tip_t=(0.60, 0.93),
                  collar_r=0.40, collar_v=0.72, collar_amp=0.36)
    add_lir_root(mb, hx=12.0, hy=12.0, angles=[math.radians(a) for a in (0, 45, 90, 135, 180, 225, 270, 315)],
                 r_join=6.0, z_join=25.0, z_join_var=6.5, b_base=2.05, a_base=1.0,
                 glass_h=12.0, glass_z0=1.2, seed=1)
    return [{"name": "city_tower_a", "mb": mb, "file": "city_tower_a.glb", "kind": "visual",
             "sharp": 46.0}]


EXPECTED["city_tower_a"] = {
    "files": ["city_tower_a.glb"], "kinds": {"city_tower_a.glb": "visual"},
    "allowed_mats": ["City_Ceramic", "City_Glass", "City_Emit"],
    "required_mats": {"city_tower_a.glb": ["City_Ceramic", "City_Glass", "City_Emit"]},
    "budget": {"city_tower_a.glb": (15000, 35000)},
    "bbox": {"city_tower_a.glb": {"x": (-12.0, 12.0), "y": (-12.0, 12.0), "z": (0.0, 130.0)}},
}


def check_tower(key, hx, hy, top):
    def fn(infos):
        info = infos[key + ".glb"]
        p = info["_pos"]
        checks = []
        checks.append(_mk("height_exact", abs(float(p[:, 2].max()) - top) < 0.03,
                          "top z = %.3f m (target %.1f m)" % (p[:, 2].max(), top)))
        checks.append(_mk("footprint", abs(float(p[:, 0].max() - p[:, 0].min()) - 2 * hx) < 0.03
                          and abs(float(p[:, 1].max() - p[:, 1].min()) - 2 * hy) < 0.03,
                          "footprint X %.2f..%.2f, Y %.2f..%.2f (target %.1f x %.1f)" % (
                              p[:, 0].min(), p[:, 0].max(), p[:, 1].min(), p[:, 1].max(), 2 * hx, 2 * hy)))
        checks.append(_mk("origin_at_base", abs(float(p[:, 2].min())) < 0.03,
                          "base z = %.3f m (origin at base)" % p[:, 2].min()))
        checks.append(_mk("centred", abs(float(p[:, 0].max() + p[:, 0].min()) / 2) < 0.06
                          and abs(float(p[:, 1].max() + p[:, 1].min()) / 2) < 0.06,
                          "bbox centre (%.2f, %.2f)" % ((p[:, 0].max() + p[:, 0].min()) / 2,
                                                       (p[:, 1].max() + p[:, 1].min()) / 2)))
        return {"checks": checks, "measurements": {"height_m": round(float(p[:, 2].max()), 2),
                                                   "footprint_m": [round(float(p[:, 0].max() - p[:, 0].min()), 2),
                                                                   round(float(p[:, 1].max() - p[:, 1].min()), 2)]}}
    return fn


SPECIFIC_CHECKS["city_tower_a"] = check_tower("city_tower_a", 12.0, 12.0, 130.0)


# ============================================================================
# CITY_TOWER_B -- two slender intertwined rib spires, 95 m, footprint 26 x 22 m
# ============================================================================
@asset_builder("city_tower_b")
def build_city_tower_b():
    mb = MB()
    th0 = 0.85

    def orbit_center(H, ang_off, phase_shift, amp=5.5, turns=1.05, shrink=0.70):
        def fn(t):
            t = np.asarray(t, dtype=np.float64)
            A = amp * (1.0 - shrink * t ** 2.0)
            th = th0 + ang_off + TAU * turns * t + phase_shift * np.sin(PI * t)
            return np.stack([A * np.cos(th), A * np.sin(th), H * t], axis=-1)
        return fn

    sp_a = SpireSpec(H=95.0, n=3, phase=0.45, twist=2.10, R0=2.00, B=1.00,
                     a_base=0.68, a_tip=0.08, b_base=0.88, b_tip=0.10, wobble=0.06,
                     core_r=0.78, center_fn=orbit_center(95.0, 0.0, 0.0))
    sp_b = SpireSpec(H=84.0, n=3, phase=2.35, twist=2.10, R0=1.95, B=0.95,
                     a_base=0.66, a_tip=0.08, b_base=0.86, b_tip=0.10, wobble=0.06,
                     core_r=0.76, center_fn=orbit_center(84.0, PI, 0.30))
    for sp, sd in ((sp_a, 11), (sp_b, 27)):
        add_lir_spire(mb, sp, tiers=((0.07, 0.32), (0.355, 0.58), (0.615, 0.80)),
                      collars=(0.337, 0.597), glass_bulge=0.26, glass_shell=0.24,
                      rib_sides=10, rib_segs=36, nu=8, nv=4, seam_r=0.07,
                      core_t=(0.06, 0.82), tip_t=(0.58, 0.94), base_ring=True,
                      collar_r=0.26, collar_v=0.46, collar_amp=0.24, seam_len=24)
    add_glass_bridge(mb, sp_a, sp_b, 44.0, half_h=2.4, bulge=0.55)
    add_glass_bridge(mb, sp_a, sp_b, 64.0, half_h=2.2, bulge=0.50)
    add_lir_root(mb, hx=13.0, hy=11.0, angles=[math.radians(a) for a in (0, 45, 90, 135, 180, 225, 315)],
                 r_join=6.0, z_join=17.0, z_join_var=6.0, b_base=2.10, a_base=1.0,
                 glass_h=11.0, glass_z0=1.0, seed=2)
    return [{"name": "city_tower_b", "mb": mb, "file": "city_tower_b.glb", "kind": "visual",
             "sharp": 46.0}]


EXPECTED["city_tower_b"] = {
    "files": ["city_tower_b.glb"], "kinds": {"city_tower_b.glb": "visual"},
    "allowed_mats": ["City_Ceramic", "City_Glass", "City_Emit"],
    "required_mats": {"city_tower_b.glb": ["City_Ceramic", "City_Glass", "City_Emit"]},
    "budget": {"city_tower_b.glb": (15000, 35000)},
    "bbox": {"city_tower_b.glb": {"x": (-13.0, 13.0), "y": (-11.0, 11.0), "z": (0.0, 95.0)}},
}
SPECIFIC_CHECKS["city_tower_b"] = check_tower("city_tower_b", 13.0, 11.0, 95.0)


# ============================================================================
# CITY_TOWER_C -- sanctuary cluster 55-75 m, footprint 34 x 28 m
# ============================================================================
@asset_builder("city_tower_c")
def build_city_tower_c():
    mb = MB()
    # main spire (75 m)
    sp_main = SpireSpec(H=75.0, n=5, phase=0.20, twist=0.85, R0=4.45, B=2.25,
                        a_base=1.00, a_tip=0.08, b_base=1.55, b_tip=0.12,
                        base=(0.0, 1.2, 0.0), wobble=0.045, core_r=1.50)
    add_lir_spire(mb, sp_main, tiers=((0.11, 0.32), (0.355, 0.56), (0.595, 0.79)),
                  collars=(0.337, 0.577), glass_bulge=0.36, glass_shell=0.28,
                  rib_sides=10, rib_segs=33, nu=7, nv=4, seam_r=0.08,
                  core_t=(0.07, 0.81), tip_t=(0.60, 0.93),
                  collar_r=0.34, collar_v=0.58, collar_amp=0.30, seam_len=20)
    # secondary spires (61 m and 56 m), leaning outward
    sp2 = SpireSpec(H=61.0, n=3, phase=0.65, twist=1.85, R0=2.85, B=1.25,
                    a_base=0.72, a_tip=0.07, b_base=0.90, b_tip=0.10,
                    base=(-8.6, -2.6, 0.0), lean=(-0.95, -0.45), lean_pow=1.65,
                    wobble=0.06, core_r=0.82)
    sp3 = SpireSpec(H=56.0, n=3, phase=2.30, twist=-1.75, R0=2.70, B=1.20,
                    a_base=0.70, a_tip=0.07, b_base=0.88, b_tip=0.10,
                    base=(8.8, -3.0, 0.0), lean=(0.95, -0.50), lean_pow=1.65,
                    wobble=0.06, core_r=0.80)
    for sp in (sp2, sp3):
        add_lir_spire(mb, sp, tiers=((0.08, 0.33), (0.365, 0.60), (0.635, 0.81)),
                      collars=(0.347, 0.617), glass_bulge=0.26, glass_shell=0.24,
                      rib_sides=9, rib_segs=25, nu=6, nv=4, seam_r=0.065,
                      core_t=(0.06, 0.82), tip_t=(0.58, 0.94), base_ring=True,
                      collar_r=0.25, collar_v=0.44, collar_amp=0.22, seam_len=16)
    # low ribbed glass pavilion in front
    add_lir_bud(mb, 0.0, 7.2, base_r=4.55, belly=2.05, H=21.0, n=5, phase=0.35,
                twist=0.50, a_base=0.62, a_tip=0.07, b_base=0.86, b_tip=0.10,
                glass_bulge=0.34, seed=5)
    # (pavilion rib/glass density is kept lower than the spires to hold the 35k budget)
    # root claws + glass skirt (footprint 34 x 28)
    add_lir_root(mb, hx=17.0, hy=14.0, angles=[math.radians(a) for a in (0, 42, 138, 180, 222, 270, 318)],
                 r_join=6.6, z_join=19.0, z_join_var=8.0, b_base=2.40, a_base=1.10,
                 glass_h=11.5, glass_z0=1.0, seed=3, glass_bulge=0.60, segs=19, sides=10)
    return [{"name": "city_tower_c", "mb": mb, "file": "city_tower_c.glb", "kind": "visual",
             "sharp": 46.0}]


EXPECTED["city_tower_c"] = {
    "files": ["city_tower_c.glb"], "kinds": {"city_tower_c.glb": "visual"},
    "allowed_mats": ["City_Ceramic", "City_Glass", "City_Emit"],
    "required_mats": {"city_tower_c.glb": ["City_Ceramic", "City_Glass", "City_Emit"]},
    "budget": {"city_tower_c.glb": (15000, 35000)},
    "bbox": {"city_tower_c.glb": {"x": (-17.0, 17.0), "y": (-14.0, 14.0), "z": (0.0, 75.0)}},
}
SPECIFIC_CHECKS["city_tower_c"] = check_tower("city_tower_c", 17.0, 14.0, 75.0)


# ============================================================================
# CITY_ARCH -- ribbed gatehouse / arcade, 42 x 14 x 45 m, opening 26 x 26 m
# ============================================================================
CA_U_LEG = 0.36
CA_HALF_OPEN = 13.0
CA_CLEAR_H = 26.0
CA_APEX = 32.0
CA_TOP = 45.0
CA_HALF_W = 21.0
CA_HALF_D = 7.0
CA_LEG_OUTER = [(0.0, 21.00), (4.0, 21.00), (10.0, 20.70), (16.0, 20.10), (21.0, 19.50), (26.0, 19.00)]

CA_TRACKS = [
    (-1.000, 0.00, "City_Ceramic"),
    (-0.985, -1.70, "City_Ceramic"),
    (-0.940, -3.60, "City_Ceramic"),
    (-0.900, -4.90, "City_Emit"),
    (-0.855, -6.15, "City_Ceramic"),
    (-0.790, -6.68, "City_Ceramic"),
    (-0.675, -6.68, "City_Glass"),
    (-0.630, -6.28, "City_Glass"),
    (-0.430, -6.28, "City_Ceramic"),
    (-0.385, -6.58, "City_Ceramic"),
    (-0.330, -6.93, "City_Ceramic"),
    (-0.270, -7.00, "City_Emit"),
    (-0.200, -6.94, "City_Ceramic"),
    (-0.155, -6.68, "City_Glass"),
    (-0.110, -6.26, "City_Glass"),
    (0.080, -6.26, "City_Ceramic"),
    (0.125, -6.50, "City_Ceramic"),
    (0.185, -6.90, "City_Ceramic"),
    (0.235, -7.00, "City_Emit"),
    (0.310, -7.00, "City_Ceramic"),
    (0.370, -6.93, "City_Ceramic"),
    (0.415, -6.60, "City_Glass"),
    (0.460, -6.28, "City_Glass"),
    (0.630, -6.28, "City_Ceramic"),
    (0.675, -6.68, "City_Ceramic"),
    (0.790, -6.68, "City_Ceramic"),
    (0.855, -6.15, "City_Emit"),
    (0.900, -4.90, "City_Ceramic"),
    (0.940, -3.60, "City_Ceramic"),
    (0.985, -1.70, "City_Ceramic"),
    (1.000, 0.00, "City_Ceramic"),
]


def ca_leg_outer(z):
    return float(smooth_curve_arr(CA_LEG_OUTER, np.array([float(z)]))[0])


def ca_boundaries(u):
    if u <= CA_U_LEG:
        v = u / CA_U_LEG
        z = 26.0 * v
        return np.array([-CA_HALF_OPEN, z]), np.array([-ca_leg_outer(z), z])
    if u >= 1.0 - CA_U_LEG:
        v = (1.0 - u) / CA_U_LEG
        z = 26.0 * v
        return np.array([CA_HALF_OPEN, z]), np.array([ca_leg_outer(z), z])
    w = (u - 0.5) / (0.5 - CA_U_LEG)
    xi = CA_HALF_OPEN * w
    zi = CA_CLEAR_H + (CA_APEX - CA_CLEAR_H) * (1.0 - abs(w) ** 0.72)
    sw = math.sin(w * PI / 2.0)
    cw = math.cos(w * PI / 2.0)
    xo = 19.0 * math.copysign(abs(sw) ** 0.80, w) if abs(w) > 1e-9 else 0.0
    zo = CA_CLEAR_H + (CA_TOP - CA_CLEAR_H) * (abs(cw) ** 0.75)
    return np.array([xi, zi]), np.array([xo, zo])


def ca_u_samples():
    zl = np.array([0.0, 2.4, 5.2, 8.2, 11.2, 14.2, 17.0, 19.6, 21.8, 23.6, 24.9, 25.6, 26.0])
    left = CA_U_LEG * zl / 26.0
    left = left[:-1]
    w = np.linspace(-1.0, 1.0, 27)
    arch = 0.5 + w * (0.5 - CA_U_LEG)
    right = 1.0 - left[::-1]
    return np.concatenate([left, arch, right])


def ca_u_at_leg_z(z):
    return CA_U_LEG * (float(z) / 26.0)


def _arch_face_y_at(tracks, c):
    cs = [t[0] for t in tracks if -0.99 <= t[0] <= 0.99]
    ys = [t[1] for t in tracks if -0.99 <= t[0] <= 0.99]
    return float(np.interp(c, cs, ys))


def ca_add_transverse(mb):
    us = []
    for z in (6.2, 13.6, 20.6):
        us.append(ca_u_at_leg_z(z))
        us.append(1.0 - ca_u_at_leg_z(z))
    for w in (-0.58, 0.0, 0.58):
        us.append(0.5 + w * (0.5 - CA_U_LEG))
    cs = np.linspace(-0.82, 0.82, 11)
    for u in us:
        c2, R, a = arch_frame(ca_boundaries, u)
        bumps = np.array([math.sin(PI * min(max((c + 0.82) / 1.64, 0.0), 1.0)) ** 0.45 for c in cs])
        rr = 0.10 + 0.46 * bumps
        ry = 0.07 + 0.20 * bumps
        for sy in (-1.0, 1.0):
            pts = []
            for ci, c in enumerate(cs):
                pts.append((c2[0] + R[0] * (c * a), sy * (CA_HALF_D - ry[ci]), c2[1] + R[1] * (c * a)))
            mb.add_tube(np.array(pts), np.stack([ry, rr], axis=1), sides=10, p=2.5,
                        mat="City_Ceramic", up=(0.0, 1.0, 0.0))


@asset_builder("city_arch")
def build_city_arch():
    mb = MB()
    sweep_ribbed_arch(mb, ca_boundaries, ca_u_samples(), CA_TRACKS)
    # knuckle beads along the inner opening rim
    leg_z = [3.8, 9.0, 14.2, 19.2, 23.4]
    u_kn = [ca_u_at_leg_z(z) for z in leg_z] + [1.0 - ca_u_at_leg_z(z) for z in leg_z]
    w_arch = [-0.62, -0.44, -0.22, 0.0, 0.22, 0.44, 0.62]
    u_kn += [0.5 + w * (0.5 - CA_U_LEG) for w in w_arch]
    for u in u_kn:
        c2, R, a = arch_frame(ca_boundaries, u)
        for sy in (-1.0, 1.0):
            q = -0.80 * a
            px = c2[0] + R[0] * q
            pz = c2[1] + R[1] * q
            r = 0.30 + 0.075 * a
            mb.add_ico((px, sy * 6.42, pz), (r * 0.92, 0.40, r * 1.05), mat="City_Ceramic",
                       subdiv=1, noise_amp=0.12, seed=71 + int(u * 977) + int(sy * 7),
                       strata=0.0, freq=2.6, clamp_y=6.98)
    # crown oculus / rose window with ceramic rosette + glowing ring on both faces
    for sy in (-1.0, 1.0):
        mb.add_ico((0.0, sy * 6.52, 37.8), (2.25, 0.36, 2.85), mat="City_Glass", subdiv=2,
                   noise_amp=0.10, seed=901 + int(sy), strata=0.0, freq=1.7, clamp_y=6.99,
                   clamp_box=((-20.5, -6.99, 0.0), (20.5, 6.99, 44.9)))
        mb.add_ico((0.0, sy * 6.62, 37.8), (0.95, 0.26, 1.35), mat="City_Emit", subdiv=2,
                   noise_amp=0.10, seed=905 + int(sy), strata=0.0, freq=2.0, clamp_y=6.99,
                   clamp_box=((-20.5, -6.99, 0.0), (20.5, 6.99, 44.9)))
        ring = [(3.05 * math.cos(TAU * j / 40), sy * 6.86, 37.8 + 3.55 * math.sin(TAU * j / 40)) for j in range(40)]
        mb.add_tube(np.array(ring), np.stack([np.full(40, 0.07), np.full(40, 0.07)], axis=1),
                    sides=6, mat="City_Emit", closed_path=True)
        # ceramic rosette petals around the oculus
        for j in range(10):
            ang = TAU * j / 10 + 0.15
            gx = 3.55 * math.cos(ang)
            gz = 37.8 + 4.0 * math.sin(ang)
            mb.add_ico((gx, sy * 6.55, gz), (0.52, 0.34, 0.88), mat="City_Ceramic", subdiv=1,
                       noise_amp=0.14, seed=930 + j + int(sy * 5), strata=0.0, freq=2.4,
                       clamp_y=6.99, clamp_box=((-20.5, -6.99, 26.0), (20.5, 6.99, 44.9)),
                       rot=np.array([[math.cos(ang - PI / 2), 0.0, -math.sin(ang - PI / 2)],
                                     [0.0, 1.0, 0.0],
                                     [math.sin(ang - PI / 2), 0.0, math.cos(ang - PI / 2)]]))
    # transverse ceramic bands
    ca_add_transverse(mb)
    # glowing waterline arcs across the pier fronts/backs
    for z_arc in (2.2,):
        for side_u in (ca_u_at_leg_z(z_arc), 1.0 - ca_u_at_leg_z(z_arc)):
            c2, R, a = arch_frame(ca_boundaries, side_u)
            for sy in (-1.0, 1.0):
                pts = []
                for c in np.linspace(-0.82, 0.82, 15):
                    yf = _arch_face_y_at(CA_TRACKS, float(c))
                    pts.append((c2[0] + R[0] * (c * a), sy * min(abs(yf) + 0.02, 6.88), c2[1] + R[1] * (c * a)))
                mb.add_tube(np.array(pts), 0.085, sides=6, mat="City_Emit", up=(0, 0, 1))
    return [{"name": "city_arch", "mb": mb, "file": "city_arch.glb", "kind": "visual", "sharp": 42.0}]


EXPECTED["city_arch"] = {
    "files": ["city_arch.glb"], "kinds": {"city_arch.glb": "visual"},
    "allowed_mats": ["City_Ceramic", "City_Glass", "City_Emit"],
    "required_mats": {"city_arch.glb": ["City_Ceramic", "City_Glass", "City_Emit"]},
    "budget": {"city_arch.glb": (15000, 35000)},
    "bbox": {"city_arch.glb": {"x": (-21.0, 21.0), "y": (-7.0, 7.0), "z": (0.0, 45.0)}},
}


def check_city_arch(infos):
    info = infos["city_arch.glb"]
    p, t = info["_pos"], info["_tris"]
    checks = []
    rv = clearance_test(p, t, 13.0 - 0.002, 0.0 + 0.002, 26.0 - 0.002, None, "city_arch 26x26")
    checks.append(_mk("clear_opening_26x26", rv["clear"],
                      "triangles inside 26x26 m free box: %d" % rv["intersecting_triangles"]))
    mid = p[np.abs(p[:, 1]) < 0.5]
    span = mid[(mid[:, 2] > 0.3) & (mid[:, 2] < 25.0)]
    half_w = float(np.abs(span[:, 0]).min())
    checks.append(_mk("opening_width_26", abs(half_w - 13.0) < 0.03,
                      "min |x| of inner pier faces = %.3f m -> opening width %.2f m" % (half_w, 2 * half_w)))
    near = p[(np.abs(np.abs(p[:, 0]) - 13.0) < 0.06) & (p[:, 2] > 25.9)]
    zh = float(near[:, 2].min())
    checks.append(_mk("opening_height_26", abs(zh - 26.0) < 0.06,
                      "inner rim z at |x|=13: %.3f m; apex z = %.2f m" % (
                          zh, float(p[np.abs(p[:, 0]) < 0.4][p[np.abs(p[:, 0]) < 0.4][:, 2] > 25.0][:, 2].min()))))
    checks.append(_mk("outer_42x14x45", abs(float(p[:, 0].max() - p[:, 0].min()) - 42.0) < 0.03
                      and abs(float(p[:, 1].max() - p[:, 1].min()) - 14.0) < 0.03
                      and abs(float(p[:, 2].max()) - 45.0) < 0.03
                      and abs(float(p[:, 2].min())) < 0.03,
                      "X %.2f..%.2f, Y %.2f..%.2f, Z %.2f..%.2f" % (
                          p[:, 0].min(), p[:, 0].max(), p[:, 1].min(), p[:, 1].max(), p[:, 2].min(), p[:, 2].max())))
    return {"checks": checks, "measurements": {"opening_width_m": round(2 * half_w, 2),
                                               "opening_height_min_m": round(zh, 2),
                                               "free_box": "26.0 x 26.0 m, full depth y in [-7, 7]",
                                               "clearance": {"26x26": rv}}}


SPECIFIC_CHECKS["city_arch"] = check_city_arch


# ============================================================================
# GATE_PYLON -- single gate buoy / pylon, 7 m above water, 2.4 m wide
# ============================================================================
@asset_builder("gate_pylon")
def build_gate_pylon():
    mb = MB()
    # --- buoy base pod (metal, submerged ballast) ----------------------------
    base_rings = []
    for (z, rx, ry) in [(-1.6, 0.30, 0.24), (-1.3, 0.52, 0.42), (-0.95, 0.70, 0.56),
                        (-0.55, 0.83, 0.66), (-0.10, 0.88, 0.70), (0.25, 0.86, 0.68),
                        (0.50, 0.74, 0.58), (0.66, 0.58, 0.46)]:
        ring = [(rx * math.cos(TAU * j / 18), ry * math.sin(TAU * j / 18), z) for j in range(18)]
        base_rings.append(ring)
    mb.add_loft(np.array(base_rings), "Gate_Metal", closed_ring=True, cap_start=True, cap_end=True,
                mat_fn=lambda i, j: "Gate_Metal" if i <= 5 else "City_Ceramic", cap_mat="Gate_Metal")
    ring = [(0.90 * math.cos(TAU * j / 32), 0.72 * math.sin(TAU * j / 32), 0.30) for j in range(32)]
    mb.add_tube(np.array(ring), 0.055, sides=6, mat="Gate_Energy", closed_path=True, up=(0, 0, 1))

    # --- central mast (cream ceramic above the waterline) --------------------
    zs = np.linspace(-1.6, 7.0, 28)
    rx_ctrl = [(-1.6, 0.42), (0.4, 0.46), (2.4, 0.39), (4.4, 0.31), (5.8, 0.24), (6.6, 0.14), (7.0, 0.02)]
    rxs = smooth_curve_arr(rx_ctrl, zs)
    xc = 0.11 * np.sin((zs + 1.6) / 8.6 * PI * 0.85)
    P = np.stack([xc, np.zeros_like(zs), zs], axis=-1)
    rad = np.broadcast_to(np.array([1.0, 0.0, 0.0]), P.shape)
    mb.add_rib(P, rad, rxs, 0.78 * rxs, sides=14, mat="City_Ceramic", p=2.1,
               mat_fn=(lambda i, j: "Gate_Metal" if zs[i] < 0.45 else "City_Ceramic"))
    ry_m = 0.78 * rxs

    # --- swept ceramic wings (define the exact 2.4 m width) ------------------
    for side in (-1.0, 1.0):
        t = np.linspace(0.0, 1.0, 27)
        z = 0.72 + 4.75 * t
        W = 0.98 * np.sin(PI * t) ** 0.8 + 0.02
        a = 0.13 + 0.07 * np.sin(PI * t) ** 0.7
        b = 0.16 + 0.36 * np.sin(PI * t) ** 0.7
        Wp = np.stack([side * W, np.zeros_like(t), z], axis=-1)
        mb.add_rib(Wp, np.broadcast_to(np.array([side, 0.0, 0.0]), Wp.shape), a, b,
                   sides=10, mat="City_Ceramic", p=2.3)
        # glass sail between mast and wing
        nu, nv = 8, 5
        grid = np.zeros((nu, nv, 3))
        for iu, u in enumerate(np.linspace(0.16, 0.86, nu)):
            zu = 0.72 + 4.75 * u
            Wu = 0.98 * math.sin(PI * u) ** 0.8 + 0.02
            for iv, v in enumerate(np.linspace(0.0, 1.0, nv)):
                xx = side * (0.30 + v * max(Wu - 0.30, 0.04))
                yy = 0.20 * math.sin(PI * v) * (0.4 + 0.6 * math.sin(PI * u) ** 0.5)
                grid[iu, iv] = (xx, yy, zu)
        mb.add_shell(grid, 0.09, "Gate_Metal", rim_mat="City_Ceramic")

    # --- leading-edge energy strip and rings on the mast ---------------------
    zz = np.linspace(0.85, 6.05, 22)
    rx_s = smooth_curve_arr(rx_ctrl, zz)
    xc_s = 0.11 * np.sin((zz + 1.6) / 8.6 * PI * 0.85)
    strip = np.stack([xc_s, -(0.78 * rx_s + 0.012), zz], axis=-1)
    mb.add_tube(strip, 0.050, sides=6, mat="Gate_Energy", up=(0, 1, 0))
    for zr in (3.35, 4.85):
        rxr = float(smooth_curve_arr(rx_ctrl, np.array([zr]))[0])
        xcr = 0.11 * math.sin((zr + 1.6) / 8.6 * PI * 0.85)
        ring = [(xcr + (rxr + 0.012) * math.cos(TAU * j / 24), (0.78 * rxr + 0.012) * math.sin(TAU * j / 24), zr)
                for j in range(24)]
        mb.add_tube(np.array(ring), 0.042, sides=6, mat="Gate_Energy", closed_path=True, up=(0, 0, 1))

    # --- beacon lantern at the crown ------------------------------------------
    xb = 0.11 * math.sin((6.22 + 1.6) / 8.6 * PI * 0.85)
    mb.add_ico((xb, 0.0, 6.28), (0.20, 0.20, 0.34), mat="Gate_Energy", subdiv=2, noise_amp=0.08,
               seed=702, strata=0.0, freq=2.0)
    mb.add_ico((xb, 0.0, 6.34), (0.10, 0.10, 0.17), mat="City_Ceramic", subdiv=1, noise_amp=0.06,
               seed=703, strata=0.0, freq=2.2, clamp_box=((-0.3, -0.25, 6.42), (0.3, 0.25, 6.78)))
    return [{"name": "gate_pylon", "mb": mb, "file": "gate_pylon.glb", "kind": "visual", "sharp": 44.0}]


EXPECTED["gate_pylon"] = {
    "files": ["gate_pylon.glb"], "kinds": {"gate_pylon.glb": "visual"},
    "allowed_mats": ["Gate_Metal", "Gate_Energy", "City_Ceramic"],
    "required_mats": {"gate_pylon.glb": ["Gate_Metal", "Gate_Energy", "City_Ceramic"]},
    "budget": {"gate_pylon.glb": (2000, 5000)},
    "bbox": {"gate_pylon.glb": {"x": (-1.2, 1.2), "y": (None, None), "z": (-1.6, 7.0)}},
}


def check_gate_pylon(infos):
    info = infos["gate_pylon.glb"]
    p = info["_pos"]
    checks = []
    w = float(p[:, 0].max() - p[:, 0].min())
    checks.append(_mk("width_2_4", abs(w - 2.4) < 0.02, "width X = %.3f m (target 2.4 m)" % w))
    checks.append(_mk("height_7_above_water", abs(float(p[:, 2].max()) - 7.0) < 0.03,
                      "top z = %.3f m above waterline; base z = %.2f m" % (p[:, 2].max(), p[:, 2].min())))
    checks.append(_mk("centred_x", abs(float(p[:, 0].max() + p[:, 0].min()) / 2) < 0.03,
                      "X bbox %.3f..%.3f" % (p[:, 0].min(), p[:, 0].max())))
    checks.append(_mk("slender", float(p[:, 1].max() - p[:, 1].min()) <= 1.8,
                      "depth Y = %.2f m" % (p[:, 1].max() - p[:, 1].min())))
    return {"checks": checks, "measurements": {"height_above_water_m": round(float(p[:, 2].max()), 2),
                                               "width_m": round(w, 2),
                                               "submerged_base_m": round(float(p[:, 2].min()), 2)}}


SPECIFIC_CHECKS["gate_pylon"] = check_gate_pylon


# ============================================================================
# START_GATE -- start/finish portal, clear opening 22 x 8 m, 28 x 5 x 12 m
# ============================================================================
SG_HALF_OPEN = 11.0
SG_CLEAR_H = 8.0
SG_APEX = 9.1
SG_TOP = 12.0
SG_TOWER_X = 12.5
SG_HALF_W = 14.0
SG_HALF_D = 2.5

SG_TRACKS = [
    (-1.000, 0.00, "City_Ceramic"),
    (-0.960, -0.70, "City_Ceramic"),
    (-0.900, -1.20, "Gate_Metal"),
    (-0.820, -1.55, "Gate_Metal"),
    (-0.740, -1.90, "Gate_Metal"),
    (-0.640, -2.02, "Gate_Metal"),
    (-0.560, -1.86, "Gate_Metal"),
    (-0.480, -1.70, "Gate_Energy"),
    (-0.240, -1.62, "Gate_Energy"),
    (0.000, -1.58, "Gate_Energy"),
    (0.240, -1.62, "Gate_Energy"),
    (0.480, -1.70, "Gate_Metal"),
    (0.560, -1.86, "Gate_Metal"),
    (0.640, -2.02, "Gate_Metal"),
    (0.740, -1.90, "Gate_Metal"),
    (0.840, -1.55, "Gate_Metal"),
    (0.920, -1.15, "City_Ceramic"),
    (0.970, -0.60, "City_Ceramic"),
    (1.000, 0.00, "City_Ceramic"),
]


def sg_boundaries(u):
    w = 2.0 * u - 1.0
    xi = SG_HALF_OPEN * w
    zi = SG_CLEAR_H + (SG_APEX - SG_CLEAR_H) * (1.0 - abs(w) ** 0.72)
    sw = math.sin(w * PI / 2.0)
    cw = math.cos(w * PI / 2.0)
    xo = 12.35 * math.copysign(abs(sw) ** 0.80, w) if abs(w) > 1e-9 else 0.0
    zo = 10.6 + 1.4 * abs(cw)
    return np.array([xi, zi]), np.array([xo, zo])


def sg_tower_R(t):
    t = np.asarray(t, dtype=np.float64)
    base = 1.5 * (1.0 - np.clip((t - 0.72) / 0.28, 0.0, 1.0) ** 1.6) ** 0.85
    a = 0.10 + 0.26 * (1.0 - t) ** 1.35   # matches SpireSpec.rib_a (a_base=0.26, a_tip=0.10)
    return np.maximum(base - a, 0.02)


def _sg_center(cx):
    def fn(t):
        t = np.asarray(t, dtype=np.float64)
        return np.stack([np.full_like(t, cx), np.zeros_like(t), 0.20 + 10.8 * t], axis=-1)
    return fn


def add_sg_tower(mb, cx, phase):
    spec = SpireSpec(H=10.8, n=3, phase=phase, twist=0.80, a_base=0.26, a_tip=0.10,
                     b_base=0.44, b_tip=0.12, wobble=0.03, core_r=0.42,
                     center_fn=_sg_center(cx), R_fn=sg_tower_R)
    add_lir_spire(mb, spec, tiers=((0.06, 0.34), (0.37, 0.66)), collars=(),
                  glass_bulge=0.05, glass_shell=0.20, rib_sides=10, rib_segs=30,
                  nu=7, nv=4, seam_t=(0.05, 0.95), seam_r=0.055, seam_len=18,
                  core_t=(0.05, 0.80), tip_t=(0.62, 0.93), base_ring=False,
                  tier_top_emit=True, emit_r_off=0.07, seam_off=-0.075,
                  mat_glass="Gate_Metal", mat_emit="Gate_Energy")
    # glowing crown lantern inside the open rib tips
    mb.add_ico((cx, 0.0, 9.42), (0.34, 0.34, 0.48), mat="Gate_Metal", subdiv=2, noise_amp=0.08,
               seed=801 + int(cx), strata=0.0, freq=2.0)
    mb.add_ico((cx, 0.0, 9.46), (0.19, 0.19, 0.28), mat="Gate_Energy", subdiv=2, noise_amp=0.08,
               seed=803 + int(cx), strata=0.0, freq=2.0)
    # metal/ceramic buoy base: touches |x| = 14.0 and |y| = 2.5 exactly
    rings = []
    for (z, rx, ry) in [(-1.6, 1.02, 1.65), (-1.2, 1.32, 2.12), (-0.75, 1.46, 2.40),
                        (-0.30, 1.50, 2.50), (0.10, 1.50, 2.50), (0.42, 1.42, 2.30),
                        (0.62, 1.28, 2.05)]:
        rings.append([(cx + rx * math.cos(TAU * j / 24), ry * math.sin(TAU * j / 24), z) for j in range(24)])
    mb.add_loft(np.array(rings), "Gate_Metal", closed_ring=True, cap_start=True, cap_end=True,
                mat_fn=lambda i, j: "Gate_Metal" if i <= 3 else "City_Ceramic", cap_mat="Gate_Metal")
    ering = [(cx + 1.43 * math.cos(TAU * j / 40), 2.42 * math.sin(TAU * j / 40), 0.30) for j in range(40)]
    mb.add_tube(np.array(ering), 0.06, sides=6, mat="Gate_Energy", closed_path=True, up=(0, 0, 1))


@asset_builder("start_gate")
def build_start_gate():
    mb = MB()
    # --- two elegant ribbed towers -------------------------------------------
    add_sg_tower(mb, -SG_TOWER_X, 0.0)      # left tower: rib 0 faces +X (inward)
    add_sg_tower(mb, SG_TOWER_X, PI)        # right tower: rib 0 faces -X (inward)
    # --- connecting arch with central energy band -----------------------------
    w_us = np.linspace(0.0, 1.0, 33)
    sweep_ribbed_arch(mb, sg_boundaries, w_us, SG_TRACKS)
    # energy strip under the arch (outside the clear box)
    pts = []
    for w in np.linspace(-0.985, 0.985, 27):
        u = 0.5 + 0.5 * w
        inner, outer = sg_boundaries(u)
        c2, R, a = arch_frame(sg_boundaries, u)
        pts.append((inner[0] + R[0] * 0.26, 0.0, inner[1] + R[1] * 0.26))
    mb.add_tube(np.array(pts), 0.065, sides=6, mat="Gate_Energy", up=(0, 0, 1))
    # crown crest pods along the top (exact max z = 12.0)
    for i, xp in enumerate([-4.4, -2.3, 0.0, 2.3, 4.4]):
        # outer z at x
        s = min(abs(xp) / 12.35, 1.0) ** (1.0 / 0.80)
        ww = (2.0 / PI) * math.asin(min(s, 1.0))
        zo = 10.6 + 1.4 * abs(math.cos(ww * PI / 2.0))
        mb.add_ico((xp, 0.0, zo - 0.08), (0.82, 1.45, 0.46), mat="City_Ceramic", subdiv=2,
                   noise_amp=0.12, seed=850 + i, strata=0.0, freq=2.0,
                   clamp_box=((-13.9, -2.2, -1.5), (13.9, 2.2, 12.0)))
    # three start-light orbs embedded in the front energy band at the crown
    for i, xp in enumerate([-1.9, 0.0, 1.9]):
        mb.add_ico((xp, -1.84, 10.42), (0.36, 0.30, 0.36), mat="Gate_Energy", subdiv=2,
                   noise_amp=0.08, seed=870 + i, strata=0.0, freq=2.2,
                   clamp_box=((-13.9, -2.48, 8.2), (13.9, 2.2, 11.9)))
        mb.add_ico((xp, -1.72, 10.42), (0.52, 0.26, 0.52), mat="City_Ceramic", subdiv=1,
                   noise_amp=0.10, seed=880 + i, strata=0.0, freq=2.4,
                   clamp_box=((-13.9, -2.48, 8.2), (13.9, 2.2, 11.9)))
    # ceramic collar rings where the arch springs from the towers
    for sx in (-1.0, 1.0):
        for zc, rr in [(8.35, 0.30), (9.55, 0.26)]:
            ring = [(sx * 11.55 + rr * math.cos(TAU * j / 20), 1.72 * math.sin(TAU * j / 20), zc) for j in range(20)]
            mb.add_tube(np.array(ring), np.stack([np.full(20, 0.22), np.full(20, 0.30)], axis=1),
                        sides=8, mat="City_Ceramic", closed_path=True, up=(0, 0, 1))
    return [{"name": "start_gate", "mb": mb, "file": "start_gate.glb", "kind": "visual", "sharp": 44.0}]


EXPECTED["start_gate"] = {
    "files": ["start_gate.glb"], "kinds": {"start_gate.glb": "visual"},
    "allowed_mats": ["Gate_Metal", "City_Ceramic", "Gate_Energy"],
    "required_mats": {"start_gate.glb": ["Gate_Metal", "City_Ceramic", "Gate_Energy"]},
    "budget": {"start_gate.glb": (6000, 22000)},
    "bbox": {"start_gate.glb": {"x": (-14.0, 14.0), "y": (-2.5, 2.5), "z": (-1.6, 12.0)}},
}


def check_start_gate(infos):
    info = infos["start_gate.glb"]
    p, t = info["_pos"], info["_tris"]
    checks = []
    rv = clearance_test(p, t, 11.0 - 0.002, 0.0 + 0.002, 8.0 - 0.002, 2.5, "start_gate 22x8")
    checks.append(_mk("clear_opening_22x8", rv["clear"],
                      "triangles inside free box |x|<=11, |y|<=2.5, z in [0,8]: %d" % rv["intersecting_triangles"]))
    # measured opening width at the tower inner faces near z ~ 1 m
    sel = p[(np.abs(p[:, 0]) < 11.6) & (p[:, 2] > 0.4) & (p[:, 2] < 7.5)]
    half_w = float(np.abs(sel[:, 0]).min()) if len(sel) else float("nan")
    checks.append(_mk("opening_width_22", abs(half_w - 11.0) < 0.03,
                      "min |x| of inner tower surfaces above waterline = %.4f m -> clear width %.3f m" % (half_w, 2 * half_w)))
    near = p[(np.abs(np.abs(p[:, 0]) - 11.0) < 0.08) & (p[:, 2] > 7.9)]
    zh = float(near[:, 2].min()) if len(near) else float("nan")
    cen = p[np.abs(p[:, 0]) < 0.6]
    za = float(cen[cen[:, 2] > 7.0][:, 2].min())
    checks.append(_mk("opening_height_min_8", abs(zh - 8.0) < 0.05,
                      "arch underside at |x|=11: %.4f m; centre clearance: %.3f m (>= 8.0)" % (zh, za)))
    checks.append(_mk("outer_28x5x12", abs(float(p[:, 0].max() - p[:, 0].min()) - 28.0) < 0.03
                      and abs(float(p[:, 1].max() - p[:, 1].min()) - 5.0) < 0.03
                      and abs(float(p[:, 2].max()) - 12.0) < 0.03
                      and abs(float(p[:, 2].min()) + 1.6) < 0.03,
                      "X %.2f..%.2f, Y %.2f..%.2f, Z %.2f..%.2f" % (
                          p[:, 0].min(), p[:, 0].max(), p[:, 1].min(), p[:, 1].max(), p[:, 2].min(), p[:, 2].max())))
    return {"checks": checks, "measurements": {
        "clear_width_m": round(2 * half_w, 3), "clear_height_min_m": round(zh, 3),
        "centre_clearance_m": round(za, 3), "free_box": "22.0 x 8.0 m, full depth y in [-2.5, 2.5]",
        "clearance": {"22x8": rv}}}


SPECIFIC_CHECKS["start_gate"] = check_start_gate


# ============================================================================
# PREVIEW / RENDER INFRASTRUCTURE (not exported; only used for PNG previews)
# ============================================================================
def _col(c):
    if isinstance(c, str):
        return hex_lin(c)
    if len(c) == 3:
        return (float(c[0]), float(c[1]), float(c[2]), 1.0)
    return tuple(float(v) for v in c)


def _ramp(nt, stops, interp="LINEAR"):
    n = nt.nodes.new("ShaderNodeValToRGB")
    cr = n.color_ramp
    cr.interpolation = interp
    els = cr.elements
    els[0].position = stops[0][0]
    els[0].color = _col(stops[0][1])
    els[1].position = stops[-1][0]
    els[1].color = _col(stops[-1][1])
    for pos, col in stops[1:-1]:
        e = els.new(pos)
        e.color = _col(col)
    return n


def _new_pv_mat(name):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return m, nt, bsdf


_PV_MAT_CACHE = {}


def pv_material(name):
    """Rich preview-only shader for a canonical material name."""
    if name in _PV_MAT_CACHE:
        return _PV_MAT_CACHE[name]
    m, nt, b = _new_pv_mat("PV_" + name)
    tc = nt.nodes.new("ShaderNodeTexCoord")

    if name == "City_Ceramic":
        # pearl ceramic with subtle warm/cool variation and fine bump
        n1 = nt.nodes.new("ShaderNodeTexNoise")
        n1.inputs["Scale"].default_value = 0.22
        n1.inputs["Detail"].default_value = 5.0
        n1.inputs["Roughness"].default_value = 0.55
        nt.links.new(tc.outputs["Object"], n1.inputs["Vector"])
        r = _ramp(nt, [(0.30, "#B9B2A2"), (0.52, "#DAD4C6"), (0.78, "#F1ECE1")], "EASE")
        nt.links.new(n1.outputs["Fac"], r.inputs["Fac"])
        nt.links.new(r.outputs["Color"], b.inputs["Base Color"])
        b.inputs["Metallic"].default_value = 0.03
        b.inputs["Roughness"].default_value = 0.21
        b.inputs["Coat Weight"].default_value = 0.55
        b.inputs["Coat Roughness"].default_value = 0.05
        b.inputs["Specular IOR Level"].default_value = 0.55
        nb = nt.nodes.new("ShaderNodeTexNoise")
        nb.inputs["Scale"].default_value = 1.7
        nb.inputs["Detail"].default_value = 4.0
        nt.links.new(tc.outputs["Object"], nb.inputs["Vector"])
        bp = nt.nodes.new("ShaderNodeBump")
        bp.inputs["Strength"].default_value = 0.10
        bp.inputs["Distance"].default_value = 0.22
        nt.links.new(nb.outputs["Fac"], bp.inputs["Height"])
        nt.links.new(bp.outputs["Normal"], b.inputs["Normal"])

    elif name == "City_Glass":
        # luminous turquoise crystal glass
        n1 = nt.nodes.new("ShaderNodeTexNoise")
        n1.inputs["Scale"].default_value = 0.30
        n1.inputs["Detail"].default_value = 4.0
        n1.inputs["Roughness"].default_value = 0.6
        nt.links.new(tc.outputs["Object"], n1.inputs["Vector"])
        r = _ramp(nt, [(0.28, "#032A38"), (0.50, "#07566A"), (0.72, "#14879A")], "EASE")
        nt.links.new(n1.outputs["Fac"], r.inputs["Fac"])
        nt.links.new(r.outputs["Color"], b.inputs["Base Color"])
        b.inputs["Metallic"].default_value = 0.62
        b.inputs["Roughness"].default_value = 0.055
        b.inputs["Coat Weight"].default_value = 1.0
        b.inputs["Coat Roughness"].default_value = 0.025
        n2 = nt.nodes.new("ShaderNodeTexNoise")
        n2.inputs["Scale"].default_value = 0.55
        n2.inputs["Detail"].default_value = 3.0
        nt.links.new(tc.outputs["Object"], n2.inputs["Vector"])
        re = _ramp(nt, [(0.35, "#054A5C"), (0.62, "#0F869A"), (0.85, "#2FC6D2")], "EASE")
        nt.links.new(n2.outputs["Fac"], re.inputs["Fac"])
        nt.links.new(re.outputs["Color"], b.inputs["Emission Color"])
        b.inputs["Emission Strength"].default_value = 0.34

    elif name == "City_Emit":
        b.inputs["Base Color"].default_value = hex_lin("#0B3A40")
        b.inputs["Roughness"].default_value = 0.3
        b.inputs["Emission Color"].default_value = hex_lin("#3AF4FF")
        b.inputs["Emission Strength"].default_value = 2.2

    elif name == "Gate_Metal":
        n1 = nt.nodes.new("ShaderNodeTexNoise")
        n1.inputs["Scale"].default_value = 0.45
        n1.inputs["Detail"].default_value = 5.0
        nt.links.new(tc.outputs["Object"], n1.inputs["Vector"])
        r = _ramp(nt, [(0.32, "#7E8890"), (0.52, "#B5BDC3"), (0.75, "#E2E6E8")], "EASE")
        nt.links.new(n1.outputs["Fac"], r.inputs["Fac"])
        nt.links.new(r.outputs["Color"], b.inputs["Base Color"])
        b.inputs["Metallic"].default_value = 0.94
        b.inputs["Roughness"].default_value = 0.19
        b.inputs["Coat Weight"].default_value = 0.35
        b.inputs["Coat Roughness"].default_value = 0.06

    elif name == "Gate_Energy":
        b.inputs["Base Color"].default_value = hex_lin("#0B3A40")
        b.inputs["Roughness"].default_value = 0.25
        b.inputs["Emission Color"].default_value = hex_lin("#42F6FF")
        b.inputs["Emission Strength"].default_value = 1.9

    elif name == "Rock_Strata":
        # rose-quartz crag: big tonal variation + tilted strata bands + crisp bump
        tc2 = nt.nodes.new("ShaderNodeTexCoord")
        mpb = nt.nodes.new("ShaderNodeMapping")
        mpb.inputs["Scale"].default_value = (0.085, 0.085, 0.13)
        nt.links.new(tc2.outputs["Object"], mpb.inputs["Vector"])
        nb = nt.nodes.new("ShaderNodeTexNoise")
        nb.inputs["Scale"].default_value = 1.0
        nb.inputs["Detail"].default_value = 7.0
        nb.inputs["Roughness"].default_value = 0.62
        nb.inputs["Distortion"].default_value = 0.8
        nt.links.new(mpb.outputs["Vector"], nb.inputs["Vector"])
        rb = _ramp(nt, [(0.28, "#4A2C2C"), (0.40, "#7A4741"), (0.50, "#A25E52"),
                        (0.60, "#C27C68"), (0.72, "#DE9F86"), (0.86, "#F4C6AB")], "EASE")
        nt.links.new(nb.outputs["Fac"], rb.inputs["Fac"])
        # tilted strata bands (world Z + gentle x tilt), strong contrast
        mps = nt.nodes.new("ShaderNodeMapping")
        mps.inputs["Rotation"].default_value = (0.0, 0.16, 0.0)
        mps.inputs["Scale"].default_value = (0.16, 0.16, 0.34)
        nt.links.new(tc2.outputs["Object"], mps.inputs["Vector"])
        wv = nt.nodes.new("ShaderNodeTexWave")
        wv.wave_type = "BANDS"
        wv.bands_direction = "Z"
        wv.inputs["Scale"].default_value = 0.72
        wv.inputs["Distortion"].default_value = 9.0
        wv.inputs["Detail"].default_value = 4.0
        wv.inputs["Detail Scale"].default_value = 1.6
        wv.inputs["Detail Roughness"].default_value = 0.62
        nt.links.new(mps.outputs["Vector"], wv.inputs["Vector"])
        rw = _ramp(nt, [(0.0, "#3E2527"), (0.22, "#7E4A42"), (0.42, "#B46E5C"),
                        (0.58, "#E0A186"), (0.74, "#F5C9AE"), (0.88, "#C98672"), (1.0, "#5A3534")], "EASE")
        nt.links.new(wv.outputs["Fac"], rw.inputs["Fac"])
        mix = nt.nodes.new("ShaderNodeMixRGB")
        mix.blend_type = "OVERLAY"
        mix.inputs["Fac"].default_value = 0.55
        nt.links.new(rb.outputs["Color"], mix.inputs["Color1"])
        nt.links.new(rw.outputs["Color"], mix.inputs["Color2"])
        nt.links.new(mix.outputs["Color"], b.inputs["Base Color"])
        b.inputs["Roughness"].default_value = 0.82
        b.inputs["Metallic"].default_value = 0.0
        # bump: strata + medium noise + fine grain
        n2 = nt.nodes.new("ShaderNodeTexNoise")
        n2.inputs["Scale"].default_value = 0.9
        n2.inputs["Detail"].default_value = 6.0
        n2.inputs["Roughness"].default_value = 0.65
        nt.links.new(tc2.outputs["Object"], n2.inputs["Vector"])
        n3 = nt.nodes.new("ShaderNodeTexNoise")
        n3.inputs["Scale"].default_value = 4.5
        n3.inputs["Detail"].default_value = 4.0
        nt.links.new(tc2.outputs["Object"], n3.inputs["Vector"])
        add = nt.nodes.new("ShaderNodeMath")
        add.operation = "MULTIPLY_ADD"
        nt.links.new(n2.outputs["Fac"], add.inputs[0])
        add.inputs[1].default_value = 0.55
        nt.links.new(wv.outputs["Fac"], add.inputs[2])
        add2 = nt.nodes.new("ShaderNodeMath")
        add2.operation = "MULTIPLY_ADD"
        nt.links.new(n3.outputs["Fac"], add2.inputs[0])
        add2.inputs[1].default_value = 0.28
        nt.links.new(add.outputs[0], add2.inputs[2])
        bp = nt.nodes.new("ShaderNodeBump")
        bp.inputs["Strength"].default_value = 0.9
        bp.inputs["Distance"].default_value = 0.9
        nt.links.new(add2.outputs[0], bp.inputs["Height"])
        nt.links.new(bp.outputs["Normal"], b.inputs["Normal"])

    elif name == "Rock_Glow":
        n1 = nt.nodes.new("ShaderNodeTexNoise")
        n1.inputs["Scale"].default_value = 1.1
        n1.inputs["Detail"].default_value = 4.0
        nt.links.new(tc.outputs["Object"], n1.inputs["Vector"])
        re = _ramp(nt, [(0.30, "#FF6A22"), (0.55, "#FF9B4A"), (0.80, "#FFD9A0")], "EASE")
        nt.links.new(n1.outputs["Fac"], re.inputs["Fac"])
        nt.links.new(re.outputs["Color"], b.inputs["Emission Color"])
        b.inputs["Base Color"].default_value = hex_lin("#FFAE74")
        b.inputs["Emission Strength"].default_value = 6.5
        b.inputs["Roughness"].default_value = 0.4

    else:
        raise KeyError("no preview shader for " + name)
    _PV_MAT_CACHE[name] = m
    return m


def pv_water_material():
    if "PV_Water" in _PV_MAT_CACHE:
        return _PV_MAT_CACHE["PV_Water"]
    m, nt, b = _new_pv_mat("PV_Water")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    n0 = nt.nodes.new("ShaderNodeTexNoise")
    n0.inputs["Scale"].default_value = 0.018
    n0.inputs["Detail"].default_value = 3.0
    nt.links.new(tc.outputs["Object"], n0.inputs["Vector"])
    r0 = _ramp(nt, [(0.35, "#042A35"), (0.55, "#07434E"), (0.75, "#0B5A63")], "EASE")
    nt.links.new(n0.outputs["Fac"], r0.inputs["Fac"])
    nt.links.new(r0.outputs["Color"], b.inputs["Base Color"])
    b.inputs["Metallic"].default_value = 0.18
    b.inputs["Roughness"].default_value = 0.055
    b.inputs["IOR"].default_value = 1.33
    b.inputs["Coat Weight"].default_value = 0.9
    b.inputs["Coat Roughness"].default_value = 0.02
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (0.45, 1.3, 1.0)
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    n1 = nt.nodes.new("ShaderNodeTexNoise")
    n1.inputs["Scale"].default_value = 0.55
    n1.inputs["Detail"].default_value = 4.0
    n1.inputs["Roughness"].default_value = 0.55
    nt.links.new(mp.outputs["Vector"], n1.inputs["Vector"])
    mp2 = nt.nodes.new("ShaderNodeMapping")
    mp2.inputs["Scale"].default_value = (1.6, 3.6, 1.0)
    nt.links.new(tc.outputs["Object"], mp2.inputs["Vector"])
    n2 = nt.nodes.new("ShaderNodeTexNoise")
    n2.inputs["Scale"].default_value = 0.9
    n2.inputs["Detail"].default_value = 2.0
    n2.inputs["Roughness"].default_value = 0.5
    nt.links.new(mp2.outputs["Vector"], n2.inputs["Vector"])
    add = nt.nodes.new("ShaderNodeMath")
    add.operation = "ADD"
    nt.links.new(n1.outputs["Fac"], add.inputs[0])
    nt.links.new(n2.outputs["Fac"], add.inputs[1])
    bp = nt.nodes.new("ShaderNodeBump")
    bp.inputs["Strength"].default_value = 0.22
    bp.inputs["Distance"].default_value = 0.42
    nt.links.new(add.outputs[0], bp.inputs["Height"])
    nt.links.new(bp.outputs["Normal"], b.inputs["Normal"])
    _PV_MAT_CACHE["PV_Water"] = m
    return m


def pv_sand_material():
    if "PV_Sand" in _PV_MAT_CACHE:
        return _PV_MAT_CACHE["PV_Sand"]
    m, nt, b = _new_pv_mat("PV_Sand")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    n1 = nt.nodes.new("ShaderNodeTexNoise")
    n1.inputs["Scale"].default_value = 0.12
    n1.inputs["Detail"].default_value = 6.0
    nt.links.new(tc.outputs["Object"], n1.inputs["Vector"])
    r = _ramp(nt, [(0.30, "#6E6350"), (0.50, "#A69674"), (0.72, "#CDBD97")], "EASE")
    nt.links.new(n1.outputs["Fac"], r.inputs["Fac"])
    nt.links.new(r.outputs["Color"], b.inputs["Base Color"])
    b.inputs["Roughness"].default_value = 0.88
    bp = nt.nodes.new("ShaderNodeBump")
    bp.inputs["Strength"].default_value = 0.35
    bp.inputs["Distance"].default_value = 0.5
    nt.links.new(n1.outputs["Fac"], bp.inputs["Height"])
    nt.links.new(bp.outputs["Normal"], b.inputs["Normal"])
    _PV_MAT_CACHE["PV_Sand"] = m
    return m


def make_pv_mesh(asset_name):
    """Copy of an asset mesh with preview materials swapped in (canonical
    materials stay untouched for GLB export)."""
    if asset_name in PV_MESHES:
        return PV_MESHES[asset_name]
    src_obj = ASSET_OBJECTS[asset_name][0][0]
    me = src_obj.data.copy()
    me.name = "PV_" + asset_name
    for i, mat in enumerate(list(me.materials)):
        me.materials[i] = pv_material(mat.name)
    PV_MESHES[asset_name] = me
    return me


# ----------------------------------------------------------------------------
# Procedural preview world (golden hour, two moons, warm sun glow)
# ----------------------------------------------------------------------------
def setup_world(sun_dir=(-0.55, -0.42, 0.26), moon_dirs=None, strength=0.95,
                horizon="#F8D8B0", low="#A9D7D8", mid="#4C9FB5", zenith="#15556F",
                sun_glow=1.15, sun_color="#FFD9A6"):
    scene = bpy.context.scene
    world = bpy.data.worlds.get("PV_World") or bpy.data.worlds.new("PV_World")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = strength
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    tc = nt.nodes.new("ShaderNodeTexCoord")
    vec = nt.nodes.new("ShaderNodeVectorMath")
    vec.operation = "NORMALIZE"
    nt.links.new(tc.outputs["Generated"], vec.inputs[0])
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(vec.outputs["Vector"], sep.inputs[0])
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value = -0.06
    mr.inputs["From Max"].default_value = 0.62
    nt.links.new(sep.outputs["Z"], mr.inputs["Value"])
    ramp = _ramp(nt, [(0.0, horizon), (0.16, low), (0.42, mid), (1.0, zenith)], "EASE")
    nt.links.new(mr.outputs["Result"], ramp.inputs["Fac"])
    col = ramp.outputs["Color"]

    sd = nrm(np.array(sun_dir, dtype=np.float64))

    def dot_node(direction):
        d = nt.nodes.new("ShaderNodeVectorMath")
        d.operation = "DOT_PRODUCT"
        nt.links.new(vec.outputs["Vector"], d.inputs[0])
        d.inputs[1].default_value = tuple(float(x) for x in direction)
        return d

    def lobe(direction, power, gain, color):
        d = dot_node(direction)
        mx = nt.nodes.new("ShaderNodeMath")
        mx.operation = "MAXIMUM"
        mx.inputs[1].default_value = 0.0
        nt.links.new(d.outputs["Value"], mx.inputs[0])
        pw = nt.nodes.new("ShaderNodeMath")
        pw.operation = "POWER"
        pw.inputs[1].default_value = power
        nt.links.new(mx.outputs[0], pw.inputs[0])
        ml = nt.nodes.new("ShaderNodeMixRGB")
        ml.blend_type = "MULTIPLY"
        ml.inputs["Fac"].default_value = 1.0
        ml.inputs["Color2"].default_value = _col(color)
        nt.links.new(pw.outputs[0], ml.inputs["Color1"])
        sc = nt.nodes.new("ShaderNodeMixRGB")
        sc.blend_type = "MULTIPLY"
        sc.inputs["Fac"].default_value = 1.0
        sc.inputs["Color2"].default_value = (gain, gain, gain, 1.0)
        nt.links.new(ml.outputs["Color"], sc.inputs["Color1"])
        return sc.outputs["Color"]

    def add_nodes(a, b):
        ad = nt.nodes.new("ShaderNodeMixRGB")
        ad.blend_type = "ADD"
        ad.inputs["Fac"].default_value = 1.0
        nt.links.new(a, ad.inputs["Color1"])
        nt.links.new(b, ad.inputs["Color2"])
        return ad.outputs["Color"]

    cur = col
    cur = add_nodes(cur, lobe(sd, 10.0, sun_glow * 0.55, sun_color))
    cur = add_nodes(cur, lobe(sd, 120.0, sun_glow * 1.6, "#FFEFD2"))
    if moon_dirs:
        for md in moon_dirs:
            direction, ang_radius, color, gain = md
            dn = nrm(np.array(direction, dtype=np.float64))
            d = dot_node(dn)
            lo = math.cos(ang_radius * 1.12)
            hi = math.cos(ang_radius * 0.78)
            mr2 = nt.nodes.new("ShaderNodeMapRange")
            mr2.clamp = True
            mr2.interpolation_type = "SMOOTHSTEP"
            mr2.inputs["From Min"].default_value = lo
            mr2.inputs["From Max"].default_value = hi
            mr2.inputs["To Min"].default_value = 0.0
            mr2.inputs["To Max"].default_value = 1.0
            nt.links.new(d.outputs["Value"], mr2.inputs["Value"])
            ml = nt.nodes.new("ShaderNodeMixRGB")
            ml.blend_type = "MULTIPLY"
            ml.inputs["Fac"].default_value = 1.0
            ml.inputs["Color2"].default_value = _col(color)
            nt.links.new(mr2.outputs["Result"], ml.inputs["Color1"])
            sc = nt.nodes.new("ShaderNodeMixRGB")
            sc.blend_type = "MULTIPLY"
            sc.inputs["Fac"].default_value = 1.0
            sc.inputs["Color2"].default_value = (gain, gain, gain, 1.0)
            nt.links.new(ml.outputs["Color"], sc.inputs["Color1"])
            cur = add_nodes(cur, sc.outputs["Color"])
            cur = add_nodes(cur, lobe(dn, 220.0, gain * 0.30, color))
    nt.links.new(cur, bg.inputs["Color"])
    return world


def setup_compositor(bloom_strength=0.55, bloom_size=0.6, threshold=1.0, exposure=0.0):
    scene = bpy.context.scene
    ng = bpy.data.node_groups.get("PV_Compositor")
    if ng is None:
        ng = bpy.data.node_groups.new("PV_Compositor", "CompositorNodeTree")
        ng.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        rl = ng.nodes.new("CompositorNodeRLayers")
        gl = ng.nodes.new("CompositorNodeGlare")
        og = ng.nodes.new("NodeGroupOutput")
        gl.name = "PV_Glare"
        ng.links.new(rl.outputs["Image"], gl.inputs["Image"])
        ng.links.new(gl.outputs["Image"], og.inputs[0])
    scene.compositing_node_group = ng
    scene.use_nodes = True
    gl = ng.nodes.get("PV_Glare")
    try:
        gl.inputs["Type"].default_value = "Bloom"
        gl.inputs["Quality"].default_value = "High"
    except Exception as e:
        print("  [warn] glare menu:", e)
    gl.inputs["Threshold"].default_value = threshold
    gl.inputs["Strength"].default_value = bloom_strength
    gl.inputs["Size"].default_value = bloom_size
    scene.view_settings.exposure = exposure


PV_MESHES = {}
_SHOT_ENV = []


def clear_preview_objects():
    """Remove all objects from the current scene (previews run after the
    .blend has been saved)."""
    for ob in list(bpy.data.objects):
        try:
            bpy.data.objects.remove(ob, do_unlink=True)
        except Exception:
            pass
    for c in list(bpy.data.collections):
        try:
            bpy.data.collections.remove(c)
        except Exception:
            pass
    _SHOT_ENV.clear()


class PV:
    """One preview render set-up."""

    def __init__(self, w=1600, h=900, samples=64, exposure=-0.2, bloom=0.36,
                 bloom_size=0.6, threshold=1.05, look="AgX - Medium High Contrast"):
        scene = bpy.context.scene
        scene.render.engine = "BLENDER_EEVEE"
        scene.render.resolution_x = w
        scene.render.resolution_y = h
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGB"
        scene.render.image_settings.color_depth = "8"
        scene.render.image_settings.compression = 20
        scene.render.film_transparent = False
        scene.render.use_motion_blur = False
        ee = scene.eevee
        ee.taa_render_samples = samples
        ee.use_raytracing = True
        try:
            ee.ray_tracing_method = "SCREEN"
        except Exception:
            pass
        try:
            rto = ee.ray_tracing_options
            rto.resolution_scale = "1"
            rto.trace_max_roughness = 0.5
            rto.use_denoise = True
            rto.screen_trace_quality = 0.5
            rto.screen_trace_thickness = 0.4
        except Exception:
            pass
        try:
            ee.use_shadows = True
            ee.shadow_ray_count = 2
            ee.shadow_step_count = 8
            ee.use_fast_gi = True
            ee.fast_gi_method = "GLOBAL_ILLUMINATION"
            ee.fast_gi_distance = 24.0
            ee.fast_gi_quality = 0.5
            ee.use_volumetric_shadows = False
        except Exception:
            pass
        scene.view_settings.view_transform = "AgX"
        try:
            scene.view_settings.look = look
        except Exception:
            pass
        scene.view_settings.exposure = exposure
        scene.view_settings.gamma = 1.0
        setup_compositor(bloom_strength=bloom, bloom_size=bloom_size,
                         threshold=threshold, exposure=exposure)

    def spawn(self, asset, loc=(0.0, 0.0, 0.0), rot_z=0.0, rot_x=0.0, rot_y=0.0, scale=1.0):
        me = make_pv_mesh(asset)
        ob = bpy.data.objects.new("PV_" + asset, me)
        bpy.context.scene.collection.objects.link(ob)
        ob.location = loc
        ob.rotation_euler = (rot_x, rot_y, rot_z)
        if np.ndim(scale) == 0:
            ob.scale = (scale, scale, scale)
        else:
            ob.scale = tuple(scale)
        return ob

    def water(self, level=0.0, size=2400.0):
        me = bpy.data.meshes.new("PV_WaterPlane")
        s = size
        me.from_pydata([(-s, -s, level), (s, -s, level), (s, s, level), (-s, s, level)], [], [(0, 1, 2, 3)])
        me.update()
        ob = bpy.data.objects.new("PV_WaterPlane", me)
        bpy.context.scene.collection.objects.link(ob)
        me.materials.append(pv_water_material())
        return ob

    def plane(self, mat, level=0.0, size=1200.0, loc=(0, 0, 0), name="PV_Plane"):
        me = bpy.data.meshes.new(name)
        s = size
        me.from_pydata([(-s, -s, 0), (s, -s, 0), (s, s, 0), (-s, s, 0)], [], [(0, 1, 2, 3)])
        me.update()
        ob = bpy.data.objects.new(name, me)
        bpy.context.scene.collection.objects.link(ob)
        ob.location = (loc[0], loc[1], level + loc[2])
        m = mat if not isinstance(mat, str) else pv_material(mat)
        me.materials.append(m)
        return ob

    def sun(self, direction=(-0.55, -0.42, 0.26), energy=5.0, color="#FFD9AE", angle=2.5):
        d = nrm(np.array(direction, dtype=np.float64))
        li = bpy.data.lights.new("PV_Sun", "SUN")
        li.energy = energy
        li.color = _col(color)[:3]
        li.angle = math.radians(angle)
        ob = bpy.data.objects.new("PV_Sun", li)
        bpy.context.scene.collection.objects.link(ob)
        ob.rotation_euler = (-Vector(d)).to_track_quat("-Z", "Y").to_euler()
        return ob

    def area(self, loc, target=(0, 0, 0), energy=800.0, size=8.0, color=(1, 1, 1),
             size_y=None, name="PV_Area", spread=180.0):
        li = bpy.data.lights.new(name, "AREA")
        li.energy = energy
        li.color = _col(color)[:3]
        li.size = size
        if size_y is not None:
            li.shape = "RECTANGLE"
            li.size_y = size_y
        try:
            li.spread = math.radians(spread)
        except Exception:
            pass
        ob = bpy.data.objects.new(name, li)
        bpy.context.scene.collection.objects.link(ob)
        ob.location = loc
        ob.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
        return ob

    def point(self, loc, energy=500.0, color=(0.4, 0.9, 1.0), radius=1.0, name="PV_Point"):
        li = bpy.data.lights.new(name, "POINT")
        li.energy = energy
        li.color = _col(color)[:3]
        li.shadow_soft_size = radius
        ob = bpy.data.objects.new(name, li)
        bpy.context.scene.collection.objects.link(ob)
        ob.location = loc
        return ob

    def spot(self, loc, target=(0, 0, 0), energy=2000.0, color=(1, 1, 1), angle=45.0,
             blend=0.5, radius=1.0, name="PV_Spot"):
        li = bpy.data.lights.new(name, "SPOT")
        li.energy = energy
        li.color = _col(color)[:3]
        li.spot_size = math.radians(angle)
        li.spot_blend = blend
        li.shadow_soft_size = radius
        ob = bpy.data.objects.new(name, li)
        bpy.context.scene.collection.objects.link(ob)
        ob.location = loc
        ob.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
        return ob

    def camera(self, loc, target=(0, 0, 0), lens=35.0, ortho_scale=None, shift_x=0.0,
               shift_y=0.0, name="PV_Cam", clip_start=0.15, clip_end=6000.0, roll=0.0):
        cam = bpy.data.cameras.new(name)
        cam.lens = lens
        cam.sensor_width = 36.0
        cam.clip_start = clip_start
        cam.clip_end = clip_end
        cam.shift_x = shift_x
        cam.shift_y = shift_y
        if ortho_scale is not None:
            cam.type = "ORTHO"
            cam.ortho_scale = ortho_scale
        ob = bpy.data.objects.new(name, cam)
        bpy.context.scene.collection.objects.link(ob)
        ob.location = loc
        q = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y")
        ob.rotation_euler = q.to_euler()
        if roll != 0.0:
            ob.rotation_euler.rotate_axis("Z", math.radians(roll))
        bpy.context.scene.camera = ob
        return ob

    def mesh_object(self, name, mb, mat_override=None, sharp_angle=38.0, flat=False):
        ob = mb_to_object(name, mb, bpy.context.scene.collection,
                          sharp_angle=sharp_angle, flat=flat)
        if mat_override is not None:
            pv = pv_material(mat_override) if isinstance(mat_override, str) else mat_override
            for i in range(len(ob.data.materials)):
                ob.data.materials[i] = pv
        return ob

    def render(self, out_name, samples=None):
        scene = bpy.context.scene
        if samples:
            scene.eevee.taa_render_samples = samples
        os.makedirs(PREVIEW_DIR, exist_ok=True)
        scene.render.filepath = os.path.join(PREVIEW_DIR, out_name)
        t = time.time()
        bpy.ops.render.render(write_still=True)
        dt = time.time() - t
        print("  [preview] %-42s %5.1fs" % (out_name, dt))
        return dt

# ============================================================================
# PREVIEW SHOTS
# ============================================================================
@preview_shot("jump_walls", ["jump_wall_a", "jump_wall_b"])
def shot_jump_walls(pv, args):
    setup_world(sun_dir=(-0.60, -0.38, 0.26), strength=0.95,
                moon_dirs=[((-0.30, 0.86, 0.42), 0.075, "#F2E6D4", 1.25),
                           ((-0.06, 0.90, 0.36), 0.034, "#E9D6C4", 1.0)])
    pv.water(0.0)
    pv.spawn("jump_wall_a", loc=(-14.6, 9.0, 0.0))
    pv.spawn("jump_wall_b", loc=(14.6, 9.0, 0.0))
    pv.sun(direction=(-0.60, -0.38, 0.26), energy=5.0, color="#FFD2A2", angle=3.0)
    pv.area((-32, -24, 15), target=(-12, 9, 3), energy=2800, size=18, color=(0.72, 0.88, 1.0), name="PV_KeyL")
    pv.area((30, -26, 11), target=(12, 9, 3), energy=1700, size=16, color=(1.0, 0.86, 0.72), name="PV_KeyR")
    pv.camera((3.5, -41.0, 5.2), target=(0.0, 9.0, 2.7), lens=31.0)
    pv.render("structures_jump_walls.png")



@preview_shot("rib_arch", ["rib_arch"])
def shot_rib_arch(pv, args):
    setup_world(sun_dir=(-0.52, -0.40, 0.24), strength=0.92,
                moon_dirs=[((-0.44, 0.80, 0.40), 0.085, "#F4E9D8", 1.35),
                           ((-0.20, 0.86, 0.34), 0.038, "#ECDDCA", 1.05)])
    pv.water(0.0)
    pv.spawn("rib_arch", loc=(0.0, 0.0, 0.0))
    pv.sun(direction=(-0.52, -0.40, 0.24), energy=4.0, color="#FFD3A6", angle=2.8)
    pv.area((-36, -40, 30), target=(-12, 0, 16), energy=4200, size=26, color=(0.74, 0.88, 1.0), name="PV_KeyL")
    pv.area((28, -44, 20), target=(6, 0, 14), energy=2200, size=22, color=(1.0, 0.86, 0.72), name="PV_KeyR")
    pv.area((0, 1.5, 14), target=(0, 0, 16), energy=2400, size=10, color=(0.25, 0.85, 1.0), name="PV_InnerGlow", spread=120)
    pv.camera((13.0, -60.0, 4.2), target=(0.0, 0.0, 12.0), lens=23.0)
    pv.render("structures_rib_arch.png")


@preview_shot("dive_barrier", ["dive_barrier"])
def shot_dive_barrier(pv, args):
    setup_world(sun_dir=(-0.58, -0.36, 0.25), strength=0.95,
                moon_dirs=[((-0.30, 0.86, 0.42), 0.075, "#F2E6D4", 1.25),
                           ((-0.06, 0.90, 0.36), 0.034, "#E9D6C4", 1.0)])
    pv.water(0.0)
    pv.spawn("dive_barrier", loc=(0.0, 0.0, 0.0))
    pv.sun(direction=(-0.58, -0.36, 0.25), energy=4.6, color="#FFD2A2", angle=3.0)
    pv.area((-46, -48, 28), target=(-14, 0, 10), energy=9000, size=30, color=(0.74, 0.88, 1.0), name="PV_KeyL")
    pv.area((38, -46, 20), target=(12, 0, 10), energy=5200, size=26, color=(1.0, 0.86, 0.72), name="PV_KeyR")
    pv.camera((14.0, -72.0, 9.0), target=(0.0, 0.0, 8.0), lens=24.0)
    pv.render("structures_dive_barrier.png")


@preview_shot("dive_barrier_underwater", ["dive_barrier"])
def shot_dive_barrier_underwater(pv, args):
    setup_world(sun_dir=(-0.58, -0.36, 0.25), strength=0.55,
                horizon="#5FB9C4", low="#2C8FA2", mid="#12566C", zenith="#062B3D",
                sun_glow=0.5, sun_color="#BFE8EE")
    pv.spawn("dive_barrier", loc=(0.0, 0.0, 0.0))
    # seabed floor & trench backdrop (preview only); no water plane from below
    sand = pv_sand_material()
    pv.plane(sand, level=-37.0, size=140.0, name="PV_Seabed")
    pv.sun(direction=(-0.25, -0.85, 0.45), energy=2.0, color="#9FE6F2", angle=8.0)
    pv.area((-4, -32, -10.5), target=(0, -4, -14), energy=2600, size=18, color=(0.55, 0.95, 1.0), name="PV_UnderKey")
    pv.area((8, 12, -11), target=(0, 0, -16), energy=2400, size=16, color=(0.5, 0.9, 1.0), name="PV_BackKey")
    pv.point((-10, -12, -11.5), energy=1000, color=(1.0, 0.72, 0.42), radius=2.0, name="PV_GlowFill1")
    pv.point((10, -6, -12.5), energy=900, color=(1.0, 0.72, 0.42), radius=2.0, name="PV_GlowFill2")
    pv.point((0, -20, -19), energy=1600, color=(0.30, 0.85, 1.0), radius=3.0, name="PV_DeepBlue")
    pv.camera((-2.0, -33.0, -20.5), target=(0.0, 2.0, -14.2), lens=19.0)
    pv.render("structures_dive_barrier_underwater.png")


# ============================================================================
# PREVIEW HELPERS (rock ground / backdrop spires for diorama shots)
# ============================================================================
def pv_add_ground(pv, rx=80.0, ry=52.0, top=0.0, cx=0.0, cy=0.0, seed=3, name="PV_Island",
                  depth=15.0, nx=64, ny=44, mat="Rock_Strata"):
    xs = np.linspace(-rx * 1.14, rx * 1.14, nx)
    ys = np.linspace(-ry * 1.14, ry * 1.14, ny)
    V = []
    for y in ys:
        for x in xs:
            rn = math.sqrt((x / rx) ** 2 + (y / ry) ** 2)
            n1 = float(fbm3(np.array([[x * 0.055 + 3.0, y * 0.055 + 1.0, 5.0]]), seed, octaves=4)[0])
            n2 = float(fbm3(np.array([[x * 0.17 + 7.0, y * 0.17 + 2.0, 9.0]]), seed + 7, octaves=3)[0])
            plat = top + 0.85 * (n1 - 0.5) + 0.35 * (n2 - 0.5)
            cliff = -depth * sstep(0.70, 1.07, rn) ** 0.9
            z = plat + cliff + 2.4 * (n2 - 0.5) * sstep(0.66, 0.96, rn)
            V.append((cx + x, cy + y, z))
    F = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            a = j * nx + i
            F.append((a, a + 1, a + nx + 1, a + nx))
    me = bpy.data.meshes.new(name)
    me.from_pydata(V, [], F)
    me.update()
    for poly in me.polygons:
        poly.use_smooth = True
    me.set_sharp_from_angle(angle=math.radians(36.0))
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    me.materials.append(pv_material(mat))
    return ob


def pv_add_spires(pv, specs, name="PV_Spires", mat="Rock_Strata"):
    """specs: [(x, y, z0, height, base_radius, seed)]."""
    mb = MB()
    for (x, y, z0, h, r, seed) in specs:
        nz, K = 16, 12
        rings = []
        for i in range(nz + 1):
            t = i / nz
            z = z0 + h * t
            rr = r * (1.0 - t) ** 0.70 * (0.74 + 0.44 * float(vnoise3(np.array([[x * 0.3 + t * 2.0 + seed, seed * 0.7, z * 0.16]]))[0]))
            cxx = x + 0.20 * r * math.sin(t * 3.0 + seed) * t
            cyy = y + 0.16 * r * math.cos(t * 2.3 + seed * 1.7) * t
            ring = []
            for j in range(K):
                a = TAU * j / K
                n = 1.0 + 0.34 * (float(vnoise3(np.array([[x * 0.2 + math.cos(a) * 1.7 + seed, math.sin(a) * 1.7, z * 0.35]]))[0]) - 0.5)
                ring.append((cxx + rr * n * math.cos(a), cyy + rr * n * math.sin(a), z))
            rings.append(ring)
        rings.append([(x + 0.20 * r * math.sin(3.0 + seed), y + 0.16 * r * math.cos(2.3 + seed * 1.7), z0 + h + 0.6)] * K)
        mb.add_loft(np.array(rings), mat, closed_ring=True, cap_start=True, cap_end=True)
    ob = mb_to_object(name, mb, bpy.context.scene.collection, sharp_angle=32.0)
    for i in range(len(ob.data.materials)):
        ob.data.materials[i] = pv_material(mat)
    return ob


CITADEL_BACKDROP = [(-60, 34, 0, 26, 8, 11), (-46, 48, 0, 40, 10, 12), (-74, 46, -8, 32, 9, 13),
                    (56, 40, 0, 33, 9, 14), (72, 30, -8, 25, 8, 15), (-14, 62, -8, 36, 11, 16),
                    (24, 60, -8, 30, 9, 17)]


@preview_shot("gate_pylon", ["gate_pylon", "city_tower_a", "city_tower_b", "city_tower_c", "city_arch"], res=(1600, 900))
def shot_gate_pylon(pv, args):
    setup_world(sun_dir=(-0.56, -0.40, 0.25), strength=0.92,
                moon_dirs=[((-0.42, 0.80, 0.42), 0.080, "#F2E6D4", 1.3),
                           ((-0.18, 0.88, 0.35), 0.036, "#E9D6C4", 1.0)])
    pv.water(0.0)
    # small far island with the citadel silhouette for depth
    pv_add_ground(pv, rx=84.0, ry=28.0, top=0.0, cx=124.0, cy=300.0, seed=14, name="PV_FarIsland", depth=10.0)
    pv.spawn("city_arch", loc=(96.0, 294.0, -0.4), rot_z=0.0, scale=0.62)
    pv.spawn("city_tower_a", loc=(122.0, 302.0, -0.4), rot_z=0.2, scale=0.64)
    pv.spawn("city_tower_b", loc=(152.0, 304.0, -0.4), rot_z=-0.3, scale=0.64)
    pv.spawn("city_tower_c", loc=(180.0, 298.0, -0.4), rot_z=3.14 + 0.4, scale=0.58)
    pv_add_spires(pv, [(-86, 190, -8, 30, 8, 4), (-116, 222, -8, 38, 9, 5), (70, 200, -8, 26, 7, 6)])
    pv.spawn("gate_pylon", loc=(-2.1, 0.0, 0.0))
    pv.spawn("gate_pylon", loc=(2.7, 6.2, 0.0), rot_z=0.15)
    pv.sun(direction=(-0.56, -0.40, 0.25), energy=4.6, color="#FFD2A2", angle=3.0)
    pv.area((-9, -11, 8), target=(-1.5, 0, 3.0), energy=900, size=7, color=(0.72, 0.88, 1.0), name="PV_Key")
    pv.area((9, -9, 6), target=(2.5, 4, 3.0), energy=650, size=6, color=(1.0, 0.84, 0.68), name="PV_Fill")
    pv.point((-2.0, -1.2, 3.4), energy=60, color=(0.3, 0.9, 1.0), radius=0.4, name="PV_Rim1")
    pv.point((2.6, 5.2, 3.2), energy=55, color=(0.3, 0.9, 1.0), radius=0.4, name="PV_Rim2")
    pv.camera((0.2, -12.6, 1.9), target=(0.7, 2.2, 3.0), lens=31.0)
    pv.render("structures_gate_pylon.png")


@preview_shot("start_gate", ["start_gate", "city_tower_a", "city_tower_b", "city_tower_c", "city_arch"], res=(1600, 900))
def shot_start_gate(pv, args):
    setup_world(sun_dir=(-0.56, -0.40, 0.24), strength=0.92,
                moon_dirs=[((-0.44, 0.78, 0.42), 0.084, "#F4E9D8", 1.3),
                           ((-0.20, 0.86, 0.35), 0.036, "#ECDDCA", 1.0)])
    pv.water(0.0)
    # far citadel on an island behind the gate
    pv_add_spires(pv, [(-58, 122, -8, 26, 8, 31), (-78, 150, -8, 36, 9, 32), (52, 130, -8, 24, 8, 33),
                       (72, 158, -8, 32, 9, 34), (-112, 190, -8, 30, 9, 35), (128, 186, -8, 28, 9, 36)])
    pv.spawn("start_gate", loc=(0.0, 0.0, 0.0))
    pv.sun(direction=(-0.56, -0.40, 0.24), energy=4.6, color="#FFD2A2", angle=2.8)
    pv.area((-32, -28, 20), target=(-6, 0, 6), energy=2600, size=20, color=(0.72, 0.88, 1.0), name="PV_KeyL")
    pv.area((30, -28, 16), target=(6, 0, 6), energy=1500, size=18, color=(1.0, 0.84, 0.68), name="PV_KeyR")
    pv.area((0, -4, 9.2), target=(0, -6, 6), energy=240, size=7, color=(0.25, 0.88, 1.0), name="PV_GateGlow", spread=140)
    pv.camera((6.6, -34.5, 2.9), target=(0.9, 0.0, 6.4), lens=31.0)
    pv.render("structures_start_gate.png")


@preview_shot("citadel", ["city_tower_a", "city_tower_b", "city_tower_c", "city_arch"], res=(1600, 900))
def shot_citadel(pv, args):
    setup_world(sun_dir=(0.52, -0.40, 0.27), strength=0.95,
                moon_dirs=[((-0.44, 0.78, 0.46), 0.088, "#F4E9D8", 1.35),
                           ((-0.20, 0.84, 0.40), 0.038, "#ECDDCA", 1.05)])
    pv.water(-9.0)
    pv_add_ground(pv, rx=88.0, ry=56.0, top=0.0, seed=3, name="PV_Island", depth=16.0)
    pv.spawn("city_tower_a", loc=(-1.0, 6.0, -0.5))
    pv.spawn("city_tower_b", loc=(-37.0, 14.0, -0.5), rot_z=0.38)
    pv.spawn("city_tower_c", loc=(35.0, 12.0, -0.5), rot_z=3.14159 - 0.32)
    pv.spawn("city_arch", loc=(2.0, -30.0, -0.6))
    pv_add_spires(pv, CITADEL_BACKDROP, name="PV_BackSpires")
    pv.sun(direction=(0.52, -0.40, 0.27), energy=5.2, color="#FFCE9C", angle=2.6)
    pv.area((-74, -62, 52), target=(-14, 0, 44), energy=30000, size=48, color=(0.70, 0.86, 1.0), name="PV_KeyL")
    pv.area((72, 4, 44), target=(14, 12, 48), energy=22000, size=38, color=(1.0, 0.76, 0.52), name="PV_RimR")
    pv.area((10, -74, 26), target=(0, -10, 30), energy=9000, size=42, color=(0.86, 0.92, 1.0), name="PV_Front")
    pv.area((2, -34, 10), target=(2, -42, 14), energy=1600, size=10, color=(0.25, 0.88, 1.0), name="PV_ArchGate", spread=150)
    pv.camera((15.0, -134.0, 4.4), target=(0.0, 14.0, 61.0), lens=20.5)
    pv.render("structures_citadel.png")


@preview_shot("city_tower_a", ["city_tower_a"], res=(1000, 1400))
def shot_city_tower_a(pv, args):
    setup_world(sun_dir=(0.52, -0.42, 0.28), strength=0.93,
                moon_dirs=[((-0.46, 0.76, 0.46), 0.085, "#F4E9D8", 1.35),
                           ((-0.22, 0.84, 0.40), 0.038, "#ECDDCA", 1.05)])
    pv.water(-8.5)
    pv_add_ground(pv, rx=26.0, ry=21.0, top=0.0, seed=6, name="PV_Plinth", depth=14.0)
    pv.spawn("city_tower_a", loc=(0.0, 0.0, -0.4))
    pv_add_spires(pv, [(-27, 30, -7, 24, 6, 41), (24, 38, -7, 30, 7, 42), (-8, 44, -7, 20, 5, 43)])
    pv.sun(direction=(0.52, -0.42, 0.28), energy=5.2, color="#FFCE9C", angle=2.6)
    pv.area((-36, -38, 42), target=(-6, 0, 52), energy=16000, size=28, color=(0.70, 0.86, 1.0), name="PV_KeyL")
    pv.area((40, 6, 36), target=(6, 4, 60), energy=13000, size=24, color=(1.0, 0.76, 0.52), name="PV_RimR")
    pv.area((4, -46, 14), target=(0, 0, 24), energy=3600, size=24, color=(0.86, 0.92, 1.0), name="PV_Front")
    pv.camera((33.0, -100.0, 6.0), target=(0.0, 0.0, 64.0), lens=27.0)
    pv.render("structures_city_tower_a.png")


@preview_shot("city_tower_b", ["city_tower_b"], res=(1000, 1400))
def shot_city_tower_b(pv, args):
    setup_world(sun_dir=(0.54, -0.40, 0.28), strength=0.93,
                moon_dirs=[((-0.44, 0.78, 0.46), 0.085, "#F4E9D8", 1.35),
                           ((-0.20, 0.84, 0.40), 0.038, "#ECDDCA", 1.05)])
    pv.water(-8.5)
    pv_add_ground(pv, rx=27.0, ry=21.0, top=0.0, seed=8, name="PV_Plinth", depth=14.0)
    pv.spawn("city_tower_b", loc=(0.0, 0.0, -0.4), rot_z=0.25)
    pv_add_spires(pv, [(-28, 30, -7, 24, 6, 51), (26, 34, -7, 28, 7, 52), (4, 46, -7, 20, 5, 53)])
    pv.sun(direction=(0.54, -0.40, 0.28), energy=5.2, color="#FFCE9C", angle=2.6)
    pv.area((-34, -36, 36), target=(-6, 0, 44), energy=13000, size=26, color=(0.70, 0.86, 1.0), name="PV_KeyL")
    pv.area((38, 4, 32), target=(6, 4, 48), energy=10000, size=22, color=(1.0, 0.76, 0.52), name="PV_RimR")
    pv.area((4, -44, 14), target=(0, 0, 22), energy=3200, size=22, color=(0.86, 0.92, 1.0), name="PV_Front")
    pv.camera((30.0, -88.0, 6.5), target=(0.0, 0.0, 47.0), lens=25.0)
    pv.render("structures_city_tower_b.png")


@preview_shot("city_tower_c", ["city_tower_c"], res=(1000, 1400))
def shot_city_tower_c(pv, args):
    setup_world(sun_dir=(0.52, -0.42, 0.28), strength=0.93,
                moon_dirs=[((-0.46, 0.76, 0.46), 0.085, "#F4E9D8", 1.35),
                           ((-0.22, 0.84, 0.40), 0.038, "#ECDDCA", 1.05)])
    pv.water(-8.5)
    pv_add_ground(pv, rx=31.0, ry=25.0, top=0.0, seed=10, name="PV_Plinth", depth=14.0)
    pv.spawn("city_tower_c", loc=(0.0, 0.0, -0.4), rot_z=3.14159 + 0.16)
    pv_add_spires(pv, [(-32, 34, -7, 26, 6, 61), (30, 38, -7, 30, 7, 62), (2, 50, -7, 22, 6, 63)])
    pv.sun(direction=(0.52, -0.42, 0.28), energy=5.2, color="#FFCE9C", angle=2.6)
    pv.area((-38, -40, 34), target=(-6, 0, 36), energy=13000, size=28, color=(0.70, 0.86, 1.0), name="PV_KeyL")
    pv.area((42, 4, 28), target=(6, 4, 38), energy=10000, size=24, color=(1.0, 0.76, 0.52), name="PV_RimR")
    pv.area((4, -46, 12), target=(0, 2, 18), energy=3400, size=24, color=(0.86, 0.92, 1.0), name="PV_Front")
    pv.camera((34.0, -80.0, 8.5), target=(0.0, 2.0, 37.0), lens=25.0)
    pv.render("structures_city_tower_c.png")


@preview_shot("city_arch", ["city_arch"], res=(1600, 900))
def shot_city_arch(pv, args):
    setup_world(sun_dir=(0.50, -0.42, 0.28), strength=0.93,
                moon_dirs=[((-0.46, 0.76, 0.46), 0.085, "#F4E9D8", 1.35),
                           ((-0.22, 0.84, 0.40), 0.038, "#ECDDCA", 1.05)])
    pv.water(-8.5)
    pv_add_ground(pv, rx=38.0, ry=23.0, top=0.0, seed=12, name="PV_Plateau", depth=14.0)
    pv.spawn("city_arch", loc=(0.0, 0.0, -0.4))
    pv_add_spires(pv, [(-34, 34, -7, 24, 6, 71), (32, 38, -7, 28, 7, 72), (0, 48, -7, 20, 5, 73)])
    pv.sun(direction=(0.50, -0.42, 0.28), energy=5.2, color="#FFCE9C", angle=2.6)
    pv.area((-40, -42, 32), target=(-8, 0, 22), energy=12000, size=28, color=(0.70, 0.86, 1.0), name="PV_KeyL")
    pv.area((42, 0, 28), target=(8, 4, 26), energy=11000, size=24, color=(1.0, 0.76, 0.52), name="PV_RimR")
    pv.area((6, -48, 10), target=(0, -4, 16), energy=3800, size=26, color=(0.86, 0.92, 1.0), name="PV_Front")
    pv.area((0, -9, 36), target=(0, -8, 38), energy=700, size=6, color=(0.25, 0.88, 1.0), name="PV_OculusGlow")
    pv.camera((15.0, -60.0, 5.0), target=(0.0, 0.0, 21.0), lens=23.5)
    pv.render("structures_city_arch.png")


@preview_shot("jump_walls", ["jump_wall_a", "jump_wall_b"], res=(1600, 900))
def shot_jump_walls(pv, args):
    setup_world(sun_dir=(-0.60, -0.36, 0.26), strength=0.93,
                moon_dirs=[((-0.34, 0.84, 0.42), 0.078, "#F2E6D4", 1.25),
                           ((-0.10, 0.90, 0.36), 0.034, "#E9D6C4", 1.0)])
    pv.water(0.0)
    pv_add_spires(pv, [(-34, 64, -8, 22, 7, 81), (-18, 78, -8, 30, 8, 82), (32, 72, -8, 26, 8, 83), (50, 58, -8, 20, 6, 84)])
    pv.spawn("jump_wall_a", loc=(-14.8, 8.0, 0.0))
    pv.spawn("jump_wall_b", loc=(14.8, 8.0, 0.0))
    pv.sun(direction=(-0.60, -0.36, 0.26), energy=4.6, color="#FFD2A2", angle=3.0)
    pv.area((-30, -22, 14), target=(-13, 8, 3), energy=2600, size=18, color=(0.72, 0.88, 1.0), name="PV_KeyL")
    pv.area((30, -24, 11), target=(13, 8, 3), energy=1700, size=16, color=(1.0, 0.86, 0.72), name="PV_KeyR")
    pv.camera((3.5, -38.0, 4.4), target=(0.0, 8.0, 2.7), lens=26.0)
    pv.render("structures_jump_walls.png")


@preview_shot("rib_arch_ortho", ["rib_arch"], res=(1100, 1100))
def shot_rib_arch_ortho(pv, args):
    setup_world(sun_dir=(-0.50, -0.55, 0.35), strength=0.9, sun_glow=0.5, moon_dirs=None)
    pv.water(0.0, size=400.0)
    pv.spawn("rib_arch", loc=(0.0, 0.0, 0.0))
    pv.sun(direction=(-0.50, -0.55, 0.35), energy=4.2, color="#FFE0BC", angle=3.0)
    pv.area((-20, -30, 26), target=(-8, 0, 14), energy=2600, size=24, color=(0.78, 0.90, 1.0), name="PV_OKeyL")
    pv.area((22, -30, 20), target=(8, 0, 14), energy=1500, size=20, color=(1.0, 0.88, 0.74), name="PV_OKeyR")
    pv.camera((0.0, -80.0, 13.5), target=(0.0, 0.0, 13.5), ortho_scale=68.0, lens=50.0)
    pv.render("structures_rib_arch_ortho.png")


@preview_shot("start_gate_ortho", ["start_gate"], res=(1100, 1100))
def shot_start_gate_ortho(pv, args):
    setup_world(sun_dir=(-0.50, -0.55, 0.35), strength=0.9, sun_glow=0.5, moon_dirs=None)
    pv.water(0.0, size=400.0)
    pv.spawn("start_gate", loc=(0.0, 0.0, 0.0))
    pv.sun(direction=(-0.50, -0.55, 0.35), energy=4.2, color="#FFE0BC", angle=3.0)
    pv.area((-14, -22, 16), target=(-5, 0, 5), energy=1600, size=16, color=(0.78, 0.90, 1.0), name="PV_OKeyL")
    pv.area((14, -22, 12), target=(5, 0, 5), energy=1000, size=14, color=(1.0, 0.88, 0.74), name="PV_OKeyR")
    pv.camera((0.0, -70.0, 5.6), target=(0.0, 0.0, 5.6), ortho_scale=40.0, lens=50.0)
    pv.render("structures_start_gate_ortho.png")


# ============================================================================
# VALIDATION
# ============================================================================
def _mk(name, ok, detail=""):
    return {"name": name, "ok": bool(ok), "detail": detail}


def _fmt_bbox(b):
    return "X[%.3f, %.3f] Y[%.3f, %.3f] Z[%.3f, %.3f]" % (
        b["min"][0], b["max"][0], b["min"][1], b["max"][1], b["min"][2], b["max"][2])


def validate_asset(key):
    exp = EXPECTED[key]
    infos = {}
    checks = []
    measurements = {}
    for fn in exp["files"]:
        path = os.path.join(MODELS_DIR, fn)
        if not os.path.exists(path):
            checks.append(_mk("file_exists:" + fn, False, "missing " + path))
            continue
        info = inspect_glb(path)
        infos[fn] = info
        kind = exp["kinds"][fn]
        node_expected = key + ("_col" if kind == "col" else "")
        checks.append(_mk("file_exists:" + fn, info["bytes"] > 800, "%d bytes" % info["bytes"]))
        checks.append(_mk("node_name:" + fn, info["nodes"] == [node_expected],
                          "nodes=%s expected=[%s]" % (info["nodes"], node_expected)))
        checks.append(_mk("single_mesh:" + fn, info["meshes"] == 1 and info["primitives"] >= 1,
                          "meshes=%d primitives=%d" % (info["meshes"], info["primitives"])))
        bad_mats = [m for m in info["materials"] if m not in MAT_ORDER]
        checks.append(_mk("canonical_materials:" + fn, len(bad_mats) == 0,
                          "materials=%s" % info["materials"]))
        allowed = exp["allowed_mats"]
        disallowed = [m for m in info["materials"] if m not in allowed]
        checks.append(_mk("allowed_materials:" + fn, len(disallowed) == 0,
                          "disallowed=%s" % disallowed))
        req = exp.get("required_mats", {}).get(fn, [])
        missing = [m for m in req if m not in info["materials"]]
        checks.append(_mk("required_materials:" + fn, len(missing) == 0,
                          "required=%s missing=%s" % (req, missing)))
        clean = (info["cameras"] == 0 and info["lights"] == 0 and info["animations"] == 0
                 and info["skins"] == 0 and info["images"] == 0 and info["textures"] == 0)
        checks.append(_mk("clean_export:" + fn, clean,
                          "cameras=%d lights=%d animations=%d skins=%d images=%d textures=%d" % (
                              info["cameras"], info["lights"], info["animations"], info["skins"],
                              info["images"], info["textures"])))
        attrs_ok = "POSITION" in info["attributes"] and "NORMAL" in info["attributes"]
        checks.append(_mk("normals_present:" + fn, attrs_ok, "attributes=%s" % info["attributes"]))
        lo, hi = exp["budget"][fn]
        checks.append(_mk("triangle_budget:" + fn, lo <= info["triangles"] <= hi,
                          "%d tris (budget %d-%d)" % (info["triangles"], lo, hi)))
        bb = bbox_of(info["_pos"])
        measurements.setdefault("bbox", {})[fn] = bb
        # GLB is Y-up: Blender (x,y,z) <-> glTF (x,z,-y)
        g_lo = info["glb_pos_min"]
        g_hi = info["glb_pos_max"]
        exp_glo = [bb["min"][0], bb["min"][2], -bb["max"][1]]
        exp_ghi = [bb["max"][0], bb["max"][2], -bb["min"][1]]
        yup_ok = all(abs(a - b) < 6e-3 for a, b in zip(g_lo + g_hi, exp_glo + exp_ghi))
        checks.append(_mk("yup_orientation:" + fn, yup_ok,
                          "glTF bbox min=%s max=%s -> Blender %s" % (g_lo, g_hi, _fmt_bbox(bb))))
        exp_bb = exp["bbox"].get(fn)
        if exp_bb:
            ok = True
            parts = []
            for ax, i in (("x", 0), ("y", 1), ("z", 2)):
                elo, ehi = exp_bb[ax]
                if elo is not None:
                    ok &= abs(bb["min"][i] - elo) <= 0.02
                if ehi is not None:
                    ok &= abs(bb["max"][i] - ehi) <= 0.02
                parts.append("%s[%.3f, %.3f]" % (ax, bb["min"][i], bb["max"][i]))
            checks.append(_mk("bbox:" + fn, ok, " ".join(parts)))
        measurements.setdefault("triangles", {})[fn] = info["triangles"]
        measurements.setdefault("materials", {})[fn] = info["materials"]
        measurements.setdefault("bytes", {})[fn] = info["bytes"]
    if key in SPECIFIC_CHECKS and all(fn in infos for fn in exp["files"]):
        spec = SPECIFIC_CHECKS[key](infos)
        checks.extend(spec.get("checks", []))
        measurements.update(spec.get("measurements", {}))
    ok_all = all(c["ok"] for c in checks)
    return {"asset": key, "ok": ok_all, "checks": checks, "measurements": measurements,
            "infos": infos}


def check_jump_wall(key, top):
    def fn(infos):
        vis = infos[key + ".glb"]
        col = infos[key + "_col.glb"]
        vp, vt = vis["_pos"], vis["_tris"]
        cp, ct = col["_pos"], col["_tris"]
        checks = []
        checks.append(_mk("visual_top_exact", abs(float(vp[:, 2].max()) - top) < 1e-3,
                          "visual crest zmax = %.4f m (target %.2f m)" % (vp[:, 2].max(), top)))
        checks.append(_mk("col_top_exact", abs(float(cp[:, 2].max()) - top) < 1e-3,
                          "col zmax = %.4f m" % cp[:, 2].max()))
        w = float(vp[:, 0].max() - vp[:, 0].min())
        cw = float(cp[:, 0].max() - cp[:, 0].min())
        checks.append(_mk("visual_width_26", abs(w - 26.0) < 1e-3, "visual width = %.4f m" % w))
        checks.append(_mk("col_width_26", abs(cw - 26.0) < 1e-3, "col width = %.4f m" % cw))
        checks.append(_mk("col_box_exact", abs(float(cp[:, 1].max() - cp[:, 1].min()) - 11.0) < 1e-3
                          and abs(float(cp[:, 2].min()) + 6.0) < 1e-3 and abs(float(cp[:, 0].min()) + 13.0) < 1e-3,
                          "col bbox X[%.2f,%.2f] Y[%.2f,%.2f] Z[%.2f,%.2f]" % (
                              cp[:, 0].min(), cp[:, 0].max(), cp[:, 1].min(), cp[:, 1].max(),
                              cp[:, 2].min(), cp[:, 2].max())))
        inside = (vp[:, 0].min() >= -13.0005 and vp[:, 0].max() <= 13.0005 and vp[:, 1].min() >= -5.5005
                  and vp[:, 1].max() <= 5.5005 and vp[:, 2].max() <= top + 0.0005 and vp[:, 2].min() >= -6.0005)
        checks.append(_mk("visual_inside_collision_box", inside,
                          "visual X[%.3f,%.3f] Y[%.3f,%.3f] Z[%.3f,%.3f]" % (
                              vp[:, 0].min(), vp[:, 0].max(), vp[:, 1].min(), vp[:, 1].max(),
                              vp[:, 2].min(), vp[:, 2].max())))
        depth = float(vp[:, 1].max() - vp[:, 1].min())
        checks.append(_mk("visual_depth_approx_11", 10.7 <= depth <= 11.0 and vp[:, 1].min() >= -5.5005 and vp[:, 1].max() <= 5.5005,
                          "visual depth Y = %.3f m within collision box [-5.5, 5.5]" % depth))
        cen = vp[np.abs(vp[:, 0]) <= 8.0]
        checks.append(_mk("even_crest_center", float(cen[:, 2].max()) >= top - 0.02,
                          "crest zmax for |x|<=8: %.4f m; min crest ridge >= %.2f" % (
                              cen[:, 2].max(), top - 0.6)))
        # tileability: end cross-section heights at |x| = 13 are symmetric and equal
        endp = vp[np.abs(np.abs(vp[:, 0]) - 13.0) < 0.02]
        zr = float(endp[:, 2].max()) if len(endp) else float("nan")
        checks.append(_mk("tile_seam_height", abs(zr - 2.35) < 0.08,
                          "end cap crest zmax = %.4f m (shared seam notch target ~2.35 m)" % zr))
        return {"checks": checks,
                "measurements": {"top_m": top, "width_m": w, "depth_visual_m": float(vp[:, 1].max() - vp[:, 1].min()),
                                 "depth_col_m": float(cp[:, 1].max() - cp[:, 1].min()),
                                 "base_z_m": float(vp[:, 2].min()), "seam_crest_z_m": zr}}
    return fn


SPECIFIC_CHECKS["jump_wall_a"] = check_jump_wall("jump_wall_a", 5.0)
SPECIFIC_CHECKS["jump_wall_b"] = check_jump_wall("jump_wall_b", 5.6)


# ============================================================================
# MAIN
# ============================================================================
BUILD_ORDER = ["rib_arch", "dive_barrier", "jump_wall_a", "jump_wall_b",
               "gate_pylon", "start_gate", "city_tower_a", "city_tower_b",
               "city_tower_c", "city_arch"]

LAYOUT = {
    "rib_arch": (0.0, 0.0),
    "dive_barrier": (90.0, 0.0),
    "jump_wall_a": (180.0, 0.0),
    "jump_wall_b": (224.0, 0.0),
    "start_gate": (280.0, 0.0),
    "gate_pylon": (330.0, 0.0),
    "city_arch": (0.0, -70.0),
    "city_tower_a": (80.0, -70.0),
    "city_tower_b": (140.0, -70.0),
    "city_tower_c": (200.0, -70.0),
}


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.unit_settings.system = "METRIC"
    sc.unit_settings.scale_length = 1.0
    sc.render.fps = 30
    return sc


def build_asset(key):
    coll = bpy.data.collections.new("ASSET_" + key)
    bpy.context.scene.collection.children.link(coll)
    t0 = time.time()
    parts = BUILDERS[key]()
    objs = []
    for part in parts:
        obj = mb_to_object(part["name"], part["mb"], coll, sharp_angle=part.get("sharp", 45.0),
                           flat=part.get("flat", False))
        obj["asset_key"] = key
        path = os.path.join(MODELS_DIR, part["file"])
        export_glb(obj, path)
        objs.append((obj, part["file"], part.get("kind", "visual")))
    dt = time.time() - t0
    print("  [build] %-14s %5.2fs  %s" % (key, dt, ", ".join(
        "%s=%d tris" % (p["file"], p["mb"].tri_count()) for p in parts)))
    ASSET_OBJECTS[key] = objs
    return objs


def layout_blend():
    """Arrange per-asset collections in a showcase grid for the .blend."""
    for key, (lx, ly) in LAYOUT.items():
        if key not in ASSET_OBJECTS:
            continue
        empt = bpy.data.objects.new("LAYOUT_" + key, None)
        empt.empty_display_type = "PLAIN_AXES"
        empt.empty_display_size = 6.0
        empt.location = (lx, ly, 0.0)
        bpy.context.scene.collection.objects.link(empt)
        for (obj, fn, kind) in ASSET_OBJECTS[key]:
            coll = obj.users_collection[0]
            coll.objects.unlink(obj)
            coll.objects.link(obj)
            obj.parent = empt
            obj.matrix_parent_inverse.identity()
            obj.location = (0.0, 14.0, 0.0) if kind == "col" else (0.0, 0.0, 0.0)


def save_blend(selected_keys):
    _ensure_dir(BLEND_DIR)
    layout_blend()
    txt = bpy.data.texts.get("README_structures") or bpy.data.texts.new("README_structures")
    lines = [
        "AETHERWAKE - structures.blend (Arbeitspaket 6.3)",
        "Generated by tools/blender/build_structures.py (source of truth).",
        "Canonical origins live in the exported GLBs; in this .blend each asset",
        "collection is parented to a LAYOUT_<asset> empty in a showcase grid",
        "(collision meshes offset +14 m in local Y).",
        "",
        "Assets: " + ", ".join(k for k in BUILD_ORDER if k in ASSET_OBJECTS),
        "Canonical materials: " + ", ".join(MAT_ORDER),
        "Blender: +Y = travel direction, +Z up, origin at waterline centre.",
        "GLB export: Y-up, one mesh node per file, no cameras/lights/animations.",
    ]
    txt.clear()
    txt.write("\n".join(lines) + "\n")
    bpy.ops.wm.save_as_mainfile(filepath=BLEND_PATH)
    print("  [blend] saved %s (%.1f KB)" % (BLEND_PATH, os.path.getsize(BLEND_PATH) / 1024.0))


def prepare_previews():
    """Snapshot preview meshes before clearing the build scene."""
    for key in ASSET_OBJECTS:
        make_pv_mesh(key)
    clear_preview_objects()


def run_previews(args, selected_keys, only_shots=None, all_assets=True):
    os.makedirs(PREVIEW_DIR, exist_ok=True)
    w, h = [int(x) for x in args.res.lower().split("x")]
    prepare_previews()
    shot_keys = [k for k in SHOTS if (only_shots is None or k in only_shots)]
    results = {}
    for sk in shot_keys:
        meta = SHOTS[sk]
        if all_assets:
            missing = [a for a in meta["assets"] if a not in ASSET_OBJECTS]
            if missing:
                print("  [preview] skip %s (missing assets %s)" % (sk, missing))
                continue
        clear_preview_objects()
        sw, sh = meta.get("res") or (w, h)
        pv = PV(w=sw, h=sh, samples=args.samples)
        t = time.time()
        try:
            meta["fn"](pv, args)
            results[sk] = round(time.time() - t, 1)
        except Exception as e:
            import traceback
            traceback.print_exc()
            print("  [preview] FAILED %s: %r" % (sk, e))
    return results


def write_report(report):
    _ensure_dir(PREVIEW_DIR)
    clean = json.loads(json.dumps(report, default=lambda o: None))
    with open(REPORT_PATH, "w") as f:
        json.dump(clean, f, indent=2, ensure_ascii=False)
    print("  [report] written %s" % REPORT_PATH)


def parse_args():
    argv = sys.argv
    argv = argv[argv.index("--") + 1:] if "--" in argv else []
    p = argparse.ArgumentParser(prog="build_structures.py")
    p.add_argument("--only", default="")
    p.add_argument("--skip-previews", action="store_true")
    p.add_argument("--skip-blend", action="store_true")
    p.add_argument("--skip-export", action="store_true")
    p.add_argument("--skip-checks", action="store_true")
    p.add_argument("--previews", default="")
    p.add_argument("--samples", type=int, default=64)
    p.add_argument("--res", default="1600x900")
    p.add_argument("--list", action="store_true")
    return p.parse_args(argv)


def _print_validation(res):
    status = "PASS" if res["ok"] else "FAIL"
    print("  [check] %-14s %s  (%d checks)" % (res["asset"], status, len(res["checks"])))
    for c in res["checks"]:
        if not c["ok"]:
            print("      FAIL %-34s %s" % (c["name"], c["detail"]))
    m = res["measurements"]
    for fn, bb in m.get("bbox", {}).items():
        print("      bbox  %-24s %s  tris=%s" % (fn, _fmt_bbox(bb), m.get("triangles", {}).get(fn)))
    for k in ("clearance", "opening", "notes"):
        if k in m:
            print("      %-8s %s" % (k, json.dumps(m[k], ensure_ascii=False)[:400]))


def main():
    args = parse_args()
    if args.list:
        print("assets:", ", ".join(k for k in BUILD_ORDER if k in BUILDERS))
        print("shots :", ", ".join(SHOTS.keys()))
        return
    reset_scene()
    _ensure_dir(MODELS_DIR)
    _ensure_dir(PREVIEW_DIR)
    only = [s.strip() for s in args.only.split(",") if s.strip()]
    keys = [k for k in BUILD_ORDER if k in BUILDERS and (not only or k in only)]
    unknown = [k for k in only if k not in BUILDERS]
    if unknown:
        print("  [warn] unknown asset keys:", unknown)
    t_start = time.time()
    print("=" * 78)
    print("AETHERWAKE structures build: %d asset(s)" % len(keys))
    print("=" * 78)
    for k in keys:
        build_asset(k)
    selected_shots = [s.strip() for s in args.previews.split(",") if s.strip()] or None
    report = {"generated_by": "tools/blender/build_structures.py",
              "blender": bpy.app.version_string,
              "assets": {}, "previews": {}, "preview_errors": []}
    full_build = (not only)
    # ---------------- validation ----------------
    if not args.skip_checks:
        print("-" * 78)
        print("VALIDATION (measured on exported GLB geometry, converted back to Blender XYZ)")
        print("-" * 78)
        for k in keys:
            try:
                res = validate_asset(k)
            except Exception as e:
                import traceback
                traceback.print_exc()
                res = {"asset": k, "ok": False, "checks": [_mk("validation_crashed", False, repr(e))],
                       "measurements": {}, "infos": {}}
            _print_validation(res)
            infos = res.pop("infos", {})
            report["assets"][k] = res
        n_ok = sum(1 for k in keys if report["assets"].get(k, {}).get("ok"))
        print("-" * 78)
        print("VALIDATION SUMMARY: %d/%d assets pass all checks" % (n_ok, len(keys)))
        for k in keys:
            if not report["assets"].get(k, {}).get("ok"):
                print("  FAILED:", k)
        print("-" * 78)
    # ---------------- save .blend ----------------
    if not args.skip_blend and full_build:
        save_blend(keys)
    # ---------------- previews ----------------
    if not args.skip_previews:
        print("PREVIEWS (EEVEE, %s, %d samples)" % (args.res, args.samples))
        results = run_previews(args, keys, only_shots=selected_shots, all_assets=full_build)
        report["previews"] = results
        print("PREVIEWS done: %d shot(s) in %.1fs" % (len(results), time.time() - t_start))
    # ---------------- report ----------------
    if full_build and not args.skip_checks:
        report["totals"] = {
            "visual_triangles": sum(
                sum(v for fn, v in report["assets"][k]["measurements"].get("triangles", {}).items()
                    if not fn.endswith("_col.glb"))
                for k in report["assets"]),
            "collision_triangles": sum(
                sum(v for fn, v in report["assets"][k]["measurements"].get("triangles", {}).items()
                    if fn.endswith("_col.glb"))
                for k in report["assets"]),
            "all_checks_pass": all(report["assets"][k]["ok"] for k in report["assets"]),
        }
        write_report(report)
    print("DONE in %.1fs" % (time.time() - t_start))


if __name__ == "__main__":
    main()
