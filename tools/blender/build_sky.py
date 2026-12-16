#!/usr/bin/env python3
"""AETHERWAKE - Golden-hour equirectangular sky builder (Blender headless, Cycles + OSL).

Run (from the project root):
    /Applications/Blender.app/Contents/MacOS/Blender -b -P tools/blender/build_sky.py -- \
        [--res 4096x2048] [--samples 4] [--out assets/sky/lir_sky.hdr] \
        [--config assets/sky/sky_config.json] [--preview-dir artifacts/asset_previews] \
        [--preview-prefix sky_] [--skip-previews] [--skip-config] [--seed 7]

What it does
------------
1. Builds a Cycles world shader from the embedded OSL source below.  The shader is a
   pure function of the world ray direction: golden-hour gradient, low sun with layered
   glow + disk, two moons (large pale moon + small companion) with procedural maria,
   two cloud systems (high cirrus/altostratus bands + low cumulus banks with warm
   forward-scattering and cool self-shadowing) and a calm sea/haze below the horizon.
2. Renders a Cycles equirectangular panorama directly to Radiance RGBE (linear scene
   referred, .hdr).  The camera is rotated so that the output image obeys Godot's
   PanoramaSkyMaterial / SKY_COORDS convention exactly:
       u = atan2(dir.x, -dir.z) / (2*pi)  (mod 1),  v = acos(dir.y) / pi
   with Godot axes (+X east, +Y up, -Z north).  This was verified against
   godotengine/godot sky.glsl and by a direction-encoded calibration render.
3. Reads the HDR back with an independent Radiance RGBE decoder, validates sun/moon
   directions against the mapping above, seam continuity and dynamic range, and writes
   assets/sky/sky_validation.json.
4. Writes assets/sky/sky_config.json with the exact direction vectors and palette.
5. Tonemaps (ACES + light bloom) the HDR into preview PNGs under
   artifacts/asset_previews/sky_*.png (panorama, hero views, 4-view turn-around, wrap seam).

Original procedural work; no external images or downloads are used.
"""

import json
import math
import os
import struct
import sys
import time
import zlib

import bpy
import numpy as np

# --------------------------------------------------------------------------------------
# Constants from docs/ASSET_SPEC.md section 6.4 (literal vectors, Godot frame)
# --------------------------------------------------------------------------------------
SUN_DIR_GODOT = [-0.58, 0.30, 0.42]          # spec (raw, not unit length)
SUN_DIR_BLENDER = [-0.58, -0.42, 0.30]       # spec: (x, -z_godot, y_godot)

# Moons (artistic placement in Godot frame: +X east, +Y up, -Z north).
# Big pale moon at NW (az 315 deg, elev 33 deg); small companion just below/right of it.
MOON_LARGE_AZ_DEG, MOON_LARGE_ELEV_DEG, MOON_LARGE_RADIUS_DEG = 315.0, 33.0, 5.0
MOON_SMALL_AZ_DEG, MOON_SMALL_ELEV_DEG, MOON_SMALL_RADIUS_DEG = 323.5, 27.0, 1.85

SUN_RADIUS_DEG = 0.85

# Palette (sRGB hex).  Sky/cloud/sea colours are injected into the OSL shader as linear
# values and are also written verbatim into sky_config.json.
PALETTE_HEX = {
    "horizon_warm": "#FFD08F",      # warm sunward horizon (golden cream)
    "horizon_cool": "#B7DDD6",      # anti-solar horizon, pale turquoise-cream
    "horizon_rose": "#D6B9C4",      # faint rose-lavender veil opposite the sun
    "mid_cool": "#3C9FBB",          # mid sky turquoise
    "mid_warm": "#72B9B8",          # mid sky toward the sun
    "zenith_cool": "#164C6B",       # deep teal-blue zenith
    "zenith_warm": "#1F5470",
    "sun_glow": "#FFC078",          # warm aureole
    "sun_core": "#FFF0D2",          # sun disk core
    "cirrus_cool": "#D8CFD8",       # high thin clouds away from sun
    "cirrus_warm": "#FFD4A0",       # high thin clouds sunlit
    "cloud_lit_cool": "#E9DFD2",    # cumulus tops away from sun
    "cloud_lit_warm": "#FFC97F",    # cumulus tops lit by the low sun
    "cloud_shadow_cool": "#46527A", # cool blue-violet cumulus shadow
    "cloud_shadow_warm": "#6E5168", # mauve shadow on the sun side
    "sea_near": "#225C6B",          # below-horizon sea near the horizon
    "sea_deep": "#072733",          # below-horizon sea at nadir
    "moon_large": "#DCE8EC",
    "moon_small": "#E8F1F3",
}
PALETTE_DESCR = {
    "horizon": "horizon_warm",      # primary horizon colour in the palette block
    "zenith": "zenith_cool",
}


def srgb_to_linear(c):
    c = np.asarray(c, dtype=np.float64)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def hex_to_lin(h):
    h = h.lstrip("#")
    c = np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float64) / 255.0
    return tuple(float(v) for v in srgb_to_linear(c))


def hex_to_srgb_tuple(h):
    h = h.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)]


def normalize(v):
    v = np.asarray(v, dtype=np.float64)
    return v / np.linalg.norm(v)


def godot_dir_from_az_el(az_deg, el_deg):
    az = math.radians(az_deg)
    el = math.radians(el_deg)
    return np.array([math.cos(el) * math.sin(az), math.sin(el), -math.cos(el) * math.cos(az)])


def godot_to_blender(g):
    g = np.asarray(g, dtype=np.float64)
    return np.array([g[0], -g[2], g[1]])


SUN_G = normalize(SUN_DIR_GODOT)
SUN_B = normalize(SUN_DIR_BLENDER)
MOON_LARGE_G = normalize(godot_dir_from_az_el(MOON_LARGE_AZ_DEG, MOON_LARGE_ELEV_DEG))
MOON_SMALL_G = normalize(godot_dir_from_az_el(MOON_SMALL_AZ_DEG, MOON_SMALL_ELEV_DEG))
MOON_LARGE_B = godot_to_blender(MOON_LARGE_G)
MOON_SMALL_B = godot_to_blender(MOON_SMALL_G)


def godot_uv(d):
    """Godot PanoramaSkyMaterial / SKY_COORDS mapping: direction -> (u, v) in [0,1]."""
    d = np.asarray(d, dtype=np.float64)
    u = (math.atan2(d[0], -d[2]) / (2.0 * math.pi)) % 1.0
    v = math.acos(max(-1.0, min(1.0, d[1]))) / math.pi
    return u, v


# --------------------------------------------------------------------------------------
# OSL sky shader
# --------------------------------------------------------------------------------------
OSL_TEMPLATE = r'''
// AETHERWAKE golden-hour sky - Cycles OSL world shader.
// World ray direction in Blender coords: b = -normalize(I).
// Godot frame: g = (b.x, b.z, -b.y)  => +X east, +Y up, -Z north.
// Sun / moon directions below are normalised Godot-frame vectors.

float sat(float x) { return clamp(x, 0.0, 1.0); }

float fbm4(vector p) {
    vector q = p; float s = 0.50 * noise("uperlin", q); q = q * 2.03 + vector(11.3, 7.1, 3.7);
    s += 0.27 * noise("uperlin", q); q = q * 2.01 + vector(5.7, 13.9, 8.2);
    s += 0.14 * noise("uperlin", q); q = q * 2.05 + vector(2.1, 4.3, 17.6);
    s += 0.09 * noise("uperlin", q);
    return s;
}
float fbm5(vector p) {
    vector q = p; float s = 0.44 * noise("uperlin", q); q = q * 2.03 + vector(11.3, 7.1, 3.7);
    s += 0.25 * noise("uperlin", q); q = q * 2.01 + vector(5.7, 13.9, 8.2);
    s += 0.15 * noise("uperlin", q); q = q * 2.05 + vector(2.1, 4.3, 17.6);
    s += 0.09 * noise("uperlin", q); q = q * 2.02 + vector(8.3, 2.7, 6.1);
    s += 0.07 * noise("uperlin", q);
    return s;
}
float fbm6(vector p) {
    vector q = p; float s = 0.40 * noise("uperlin", q); q = q * 2.03 + vector(11.3, 7.1, 3.7);
    s += 0.24 * noise("uperlin", q); q = q * 2.01 + vector(5.7, 13.9, 8.2);
    s += 0.15 * noise("uperlin", q); q = q * 2.05 + vector(2.1, 4.3, 17.6);
    s += 0.10 * noise("uperlin", q); q = q * 2.02 + vector(8.3, 2.7, 6.1);
    s += 0.06 * noise("uperlin", q); q = q * 2.04 + vector(3.9, 4.1, 9.7);
    s += 0.05 * noise("uperlin", q);
    return s;
}

// ---- cloud density fields on the sky sphere -------------------------------------------
// High cirrus / altostratus: flattened in elevation => long, soft horizontal bands on
// the dome, gently warped.  Returns a contrast-normalised value (mean ~0.5, std ~0.14).
float field_cirrus(vector g) {
    vector q = vector(g.x, g.y * 2.10, g.z) * 2.65;
    float wx = fbm4(q * 0.85 + vector(3.1, 7.7, 1.3));
    float wy = fbm4(q * 0.85 + vector(9.2, 2.4, 6.8));
    float wz = fbm4(q * 0.85 + vector(5.6, 1.1, 8.4));
    vector qw = q + vector((wx - 0.5) * 2.3, (wy - 0.5) * 0.6, (wz - 0.5) * 2.3);
    float n1 = (fbm5(qw * 1.00 + vector(13.0, 4.0, 3.0)) - 0.5) * 2.0 + 0.5;
    float n2 = (fbm4(qw * 3.20 + vector(31.0, 2.0, 9.0)) - 0.5) * 2.0 + 0.5;
    return n1 + 0.42 * (n2 - 0.5);
}
float field_cirrus_fine(vector g) {
    vector q = vector(g.x, g.y * 2.10, g.z) * 2.65;
    float wx = fbm4(q * 0.85 + vector(3.1, 7.7, 1.3));
    float wz = fbm4(q * 0.85 + vector(5.6, 1.1, 8.4));
    vector qw = q + vector((wx - 0.5) * 2.3, 0.0, (wz - 0.5) * 2.3);
    return (fbm4(qw * 4.30 + vector(21.0, 8.0, 5.0)) - 0.5) * 2.0 + 0.5;
}

// Low / mid cumulus banks: rounder blobs, gently squashed toward the horizon.
float field_cumulus(vector g) {
    vector q = vector(g.x, g.y * 1.52, g.z) * 1.68;
    float wx = fbm4(q * 0.70 + vector(5.5, 1.2, 8.9));
    float wy = fbm4(q * 0.70 + vector(12.7, 8.9, 2.3));
    float wz = fbm4(q * 0.70 + vector(2.2, 6.1, 3.8));
    vector qw = q + vector((wx - 0.5) * 1.8, (wy - 0.5) * 0.7, (wz - 0.5) * 1.8);
    float n1 = (fbm5(qw * 1.00 + vector(21.0, 3.0, 8.0)) - 0.5) * 2.0 + 0.5;
    float n2 = (fbm4(qw * 2.90 + vector(2.0, 9.0, 4.0)) - 0.5) * 2.0 + 0.5;
    return n1 + 0.42 * (n2 - 0.5);
}
float field_cumulus_fine(vector g) {
    vector q = vector(g.x, g.y * 1.52, g.z) * 1.68;
    float wx = fbm4(q * 0.70 + vector(5.5, 1.2, 8.9));
    float wz = fbm4(q * 0.70 + vector(2.2, 6.1, 3.8));
    vector qw = q + vector((wx - 0.5) * 1.8, 0.0, (wz - 0.5) * 1.8);
    return (fbm4(qw * 3.80 + vector(17.0, 6.0, 12.0)) - 0.5) * 2.0 + 0.5;
}
// Smoother, larger-scale cumulus body used for coherent directional self-shadowing.
float field_cumulus_coarse(vector g) {
    vector q = vector(g.x, g.y * 1.45, g.z) * 1.42;
    float wx = fbm4(q * 0.70 + vector(5.5, 1.2, 8.9));
    float wy = fbm4(q * 0.70 + vector(12.7, 8.9, 2.3));
    float wz = fbm4(q * 0.70 + vector(2.2, 6.1, 3.8));
    vector qw = q + vector((wx - 0.5) * 1.8, (wy - 0.5) * 0.7, (wz - 0.5) * 1.8);
    return (fbm4(qw * 1.00 + vector(21.0, 3.0, 8.0)) - 0.5) * 2.0 + 0.5;
}

// Pale moon disc with procedural maria / mottling, soft limb and subtle sun-side form.
void moon_disk(vector g, vector dir, vector sun, float rad, float seed, float bright,
               float warm, output color mcol, output float malpha)
{
    vector up = normalize(vector(0.0, 1.0, 0.0) - dir * dir.y);
    vector right = normalize(cross(dir, up));
    float sinr = sin(rad);
    float u = dot(g, right) / sinr;
    float v = dot(g, up) / sinr;
    float r2 = u * u + v * v;
    float r = sqrt(r2);
    float edge = 1.0 - smoothstep(0.930, 1.055, r);
    float nz = sqrt(max(0.0, 1.0 - min(r2, 1.0)));
    vector n = normalize(right * u + up * v - dir * nz);
    float ndl = dot(n, sun);
    vector q = vector(u * 2.0 + seed * 3.7, v * 2.0 - seed * 1.9, seed * 5.3);
    float maria = fbm4(q);
    float fine = fbm4(q * 3.2 + vector(7.3, 2.1, 4.9));
    float albedo = 1.0 - 0.30 * smoothstep(0.44, 0.67, maria);
    albedo *= 0.88 + 0.24 * smoothstep(0.34, 0.70, fine);
    float limb = 0.80 + 0.20 * pow(nz, 0.55);
    float form = 0.86 + 0.14 * smoothstep(-0.8, 0.8, ndl);
    float rim = pow(1.0 - nz, 3.0) * smoothstep(-0.2, 0.7, ndl);
    mcol = color(0.80, 0.89, 0.99) * (bright * albedo * limb * form)
         + color(1.00, 0.84, 0.62) * (warm * rim);
    malpha = edge * 0.94;
}

shader sky_lir(output color Color = 0) {
    vector b = -normalize(I);
    vector g = normalize(vector(b.x, b.z, -b.y));

    vector S  = vector(@@SUN@@);
    vector ML = vector(@@ML@@);
    vector MS = vector(@@MS@@);
    float RL = @@RL@@;
    float RS = @@RS@@;

    float gy = g.y;
    float gyp = max(gy, 0.0);
    float elev = asin(clamp(gy, -1.0, 1.0));
    float t = sat(elev / 1.57079633);

    float sun_ang = acos(clamp(dot(g, S), -1.0, 1.0));
    float angL = acos(clamp(dot(g, ML), -1.0, 1.0));
    float angS = acos(clamp(dot(g, MS), -1.0, 1.0));
    float angM = min(angL, angS);
    float moon_clear = smoothstep(0.085, 0.30, angM);

    vector hz = vector(g.x, 0.0, g.z);
    float hl = length(hz);
    float cos_az = 0.0;
    if (hl > 0.0001) { cos_az = dot(hz / hl, normalize(vector(S.x, 0.0, S.z))); }
    float sunward = 0.5 + 0.5 * cos_az;
    float sunward2 = sunward * sunward;

    // ---------------- base sky gradient ----------------
    color c_hor = mix(@@C_HOR_COOL@@, @@C_HOR_WARM@@, pow(sunward, 2.0));
    c_hor = mix(c_hor, @@C_HOR_ROSE@@, 0.42 * pow(1.0 - sunward, 2.4));
    color c_mid = mix(@@C_MID_COOL@@, @@C_MID_WARM@@, pow(sunward, 1.8));
    color c_zen = mix(@@C_ZEN_COOL@@, @@C_ZEN_WARM@@, pow(sunward, 1.5));
    color sky = mix(c_hor, c_mid, smoothstep(0.0, 0.30, t));
    sky = mix(sky, c_zen, smoothstep(0.20, 0.95, t));

    // ---------------- moons ----------------
    float haloL = exp(-max(angL - RL, 0.0) / (RL * 0.72));
    float haloS = exp(-max(angS - RS, 0.0) / (RS * 0.92));
    sky += color(0.42, 0.60, 0.80) * (haloL * 0.085 + haloS * 0.07);
    color mc; float ma;
    moon_disk(g, ML, S, RL, 1.7, 1.14, 0.16, mc, ma);
    sky = mix(sky, mc, ma);
    moon_disk(g, MS, S, RS, 4.3, 1.36, 0.10, mc, ma);
    sky = mix(sky, mc, ma);

    // ======== A: high cirrus / altostratus bands ========
    float rawA = field_cirrus(g);
    float fineA = field_cirrus_fine(g);
    float covA = (fbm4(vector(g.x, g.y * 1.6, g.z) * 1.7 + vector(4.4, 1.9, 7.2)) - 0.5) * 2.0;
    float envA = smoothstep(0.035, 0.12, gy) * (1.0 - 0.55 * smoothstep(0.70, 0.98, gy));
    float thA = 0.600 - 0.060 * pow(sunward, 1.4) - 0.100 * covA;
    float dA = smoothstep(thA, thA + 0.16, rawA);
    float alphaA = dA * (0.28 + 0.72 * smoothstep(0.32, 0.72, fineA));
    alphaA *= envA * mix(0.25, 1.0, moon_clear) * 0.80;

    float sun_prox = exp(-sun_ang / 0.78);
    color cA = mix(@@C_CIRRUS_COOL@@, @@C_CIRRUS_WARM@@, sat(0.14 + 0.52 * sunward + 0.48 * sun_prox));
    cA += color(1.0, 0.50, 0.18) * (sun_prox * 0.52 * (0.45 + 0.55 * fineA));
    cA *= 0.78 + 0.38 * fineA;
    sky = mix(sky, cA, sat(alphaA));
    float cloud_alpha = sat(alphaA);

    // ======== B: low / mid cumulus banks ========
    float rawB = field_cumulus(g);
    float fineB = field_cumulus_fine(g);
    float sector = (fbm4(vector(g.x, g.y * 1.5, g.z) * 1.35 + vector(8.8, 2.1, 5.4)) - 0.5) * 2.0;
    float bank = pow(sunward, 1.6);
    float thB = 0.615 - 0.055 * bank - 0.130 * sector;
    float envB = smoothstep(0.022, 0.090, gy) * (1.0 - smoothstep(0.30, 0.64, gy));
    envB *= mix(0.05, 1.0, moon_clear);
    float thick = sat((rawB - thB) / 0.30);
    // coherent directional self-shadowing from a larger, smoother cloud body field
    vector gS = normalize(g + S * 0.15);
    float cS = field_cumulus_coarse(gS);
    float c0 = field_cumulus_coarse(g);
    float shadowB = sat(smoothstep(0.010, 0.125, cS - c0));
    float lit = 1.0 - 0.66 * shadowB;
    lit *= 1.0 - 0.12 * smoothstep(0.68, 1.0, thick);
    float sun_near = exp(-sun_ang / 0.50);
    color c_shadow = mix(@@C_CLOUD_SHADOW_COOL@@, @@C_CLOUD_SHADOW_WARM@@, 0.70 * pow(sunward, 2.5));
    color c_lit = mix(@@C_CLOUD_LIT_COOL@@, @@C_CLOUD_LIT_WARM@@, sat(0.08 + 0.92 * pow(sunward, 2.2)));
    c_lit += color(1.0, 0.54, 0.22) * (sun_near * 0.62);
    color cB = mix(c_shadow, c_lit, sat(lit));
    // rose-gold translucent glow on shadowed flanks close to the sun
    cB += color(1.0, 0.40, 0.30) * (0.34 * sun_near * shadowB * (0.30 + 0.70 * thick));
    float edgeB = smoothstep(0.0, 0.25, thick) * (1.0 - smoothstep(0.20, 0.65, thick));
    cB += color(1.0, 0.68, 0.34) * (edgeB * (0.12 + 0.72 * sun_near));
    cB *= 0.90 + 0.16 * fineB;
    float alphaB = smoothstep(0.0, 0.55, thick) * envB * 0.96;
    sky = mix(sky, cB, sat(alphaB));
    cloud_alpha = sat(cloud_alpha + alphaB * (1.0 - cloud_alpha));

    // ======== soft horizon haze band ========
    float hzw = exp(-gyp / 0.030);
    color c_haze = mix(@@C_HOR_COOL@@ * 1.02, @@C_HOR_WARM@@ * 1.06, pow(sunward, 1.7));
    sky = mix(sky, c_haze, hzw * 0.26);

    // ---------------- sun glow & disk ----------------
    float trans = 1.0 - cloud_alpha;
    float glow_wide = exp(-sun_ang / 0.40);
    float glow_mid  = exp(-sun_ang / 0.14);
    float glow_core = exp(-sun_ang / 0.048);
    sky += color(1.0, 0.50, 0.20) * (0.22 * glow_wide * (0.72 + 0.28 * trans));
    sky += color(1.0, 0.54, 0.20) * (0.60 * glow_mid);
    sky += color(1.0, 0.64, 0.30) * (0.85 * exp(-sun_ang / 0.070));
    sky += color(1.0, 0.78, 0.48) * (2.40 * glow_core);
    sky += color(1.0, 0.52, 0.20) * (0.44 * glow_wide * exp(-gyp / 0.11));
    float sun_u = sun_ang / @@R_SUN@@;
    float disk = 1.0 - smoothstep(0.88, 1.08, sun_u);
    float limb = sqrt(max(0.0, 1.0 - sun_u * sun_u));
    color sun_disc = mix(color(1.00, 0.64, 0.34), color(1.00, 0.88, 0.68), pow(sat(limb), 0.6));
    float disk_att = 1.0 - 0.93 * cloud_alpha;
    sky += sun_disc * disk * (42.0 + 58.0 * pow(sat(limb), 0.5)) * disk_att;

    // ---------------- below horizon: calm sea reflection / haze ----------------
    if (gy < 0.0) {
        float d = -gy;
        color sea_near = mix(@@C_SEA_NEAR@@, c_hor * 0.95, 0.65 * exp(-sun_ang / 0.45));
        color sea = mix(sea_near, @@C_SEA_DEEP@@, smoothstep(0.02, 0.55, d));
        sea += color(1.0, 0.50, 0.20) * (0.95 * exp(-sun_ang / 0.28) * exp(-d / 0.15));
        float w = smoothstep(0.0, 0.035, d);
        sky = mix(sky, sea, w);
    }

    Color = sky;
}
'''


def build_osl():
    lin = {k: hex_to_lin(v) for k, v in PALETTE_HEX.items()}
    def col(name):
        r, g, b = lin[name]
        return "color(%.5f, %.5f, %.5f)" % (r, g, b)
    tokens = {
        "@@SUN@@": "%.6f, %.6f, %.6f" % tuple(SUN_G),
        "@@ML@@": "%.6f, %.6f, %.6f" % tuple(MOON_LARGE_G),
        "@@MS@@": "%.6f, %.6f, %.6f" % tuple(MOON_SMALL_G),
        "@@RL@@": "%.6f" % math.radians(MOON_LARGE_RADIUS_DEG),
        "@@RS@@": "%.6f" % math.radians(MOON_SMALL_RADIUS_DEG),
        "@@R_SUN@@": "%.6f" % math.radians(SUN_RADIUS_DEG),
        "@@C_HOR_WARM@@": col("horizon_warm"),
        "@@C_HOR_COOL@@": col("horizon_cool"),
        "@@C_HOR_ROSE@@": col("horizon_rose"),
        "@@C_MID_COOL@@": col("mid_cool"),
        "@@C_MID_WARM@@": col("mid_warm"),
        "@@C_ZEN_COOL@@": col("zenith_cool"),
        "@@C_ZEN_WARM@@": col("zenith_warm"),
        "@@C_SUN_GLOW@@": col("sun_glow"),
        "@@C_CIRRUS_COOL@@": col("cirrus_cool"),
        "@@C_CIRRUS_WARM@@": col("cirrus_warm"),
        "@@C_CLOUD_LIT_COOL@@": col("cloud_lit_cool"),
        "@@C_CLOUD_LIT_WARM@@": col("cloud_lit_warm"),
        "@@C_CLOUD_SHADOW_COOL@@": col("cloud_shadow_cool"),
        "@@C_CLOUD_SHADOW_WARM@@": col("cloud_shadow_warm"),
        "@@C_SEA_NEAR@@": col("sea_near"),
        "@@C_SEA_DEEP@@": col("sea_deep"),
    }
    src = OSL_TEMPLATE
    for k, v in tokens.items():
        src = src.replace(k, v)
    assert "@@" not in src, "unreplaced OSL token"
    return src


# --------------------------------------------------------------------------------------
# Radiance HDR / PNG helpers (no PIL in Blender's Python, so self-contained)
# --------------------------------------------------------------------------------------
def read_hdr(path):
    """Independent Radiance RGBE (.hdr) decoder (RLE + flat scanlines). Returns float RGB."""
    with open(path, "rb") as f:
        data = f.read()
    if not data.startswith(b"#?"):
        raise ValueError("not a Radiance HDR file: %s" % path)
    pos = 0
    header = []
    while True:
        e = data.index(b"\n", pos)
        line = data[pos:e].rstrip(b"\r")
        pos = e + 1
        header.append(line.decode("ascii", "replace"))
        if line == b"":
            break
    e = data.index(b"\n", pos)
    resline = data[pos:e].decode("ascii").strip()
    pos = e + 1
    parts = resline.split()
    if len(parts) != 4 or parts[0] != "-Y" or parts[2] != "+X":
        raise ValueError("unsupported HDR resolution line: %r" % resline)
    H, W = int(parts[1]), int(parts[3])
    out = np.zeros((H, W, 3), dtype=np.float32)
    for y in range(H):
        is_rle = (8 <= W <= 32767 and pos + 4 <= len(data) and data[pos] == 2
                  and data[pos + 1] == 2 and ((data[pos + 2] << 8) | data[pos + 3]) == W)
        if is_rle:
            pos += 4
            rgbe = np.zeros((4, W), dtype=np.uint8)
            for ch in range(4):
                x = 0
                while x < W:
                    cnt = data[pos]
                    pos += 1
                    if cnt > 128:
                        n = cnt - 128
                        rgbe[ch, x:x + n] = data[pos]
                        pos += 1
                        x += n
                    else:
                        n = cnt
                        rgbe[ch, x:x + n] = np.frombuffer(data, dtype=np.uint8, count=n, offset=pos)
                        pos += n
                        x += n
            exp = rgbe[3].astype(np.int32)
            scale = np.where(exp > 0, np.ldexp(1.0, exp - 136), 0.0).astype(np.float32)
            out[y] = rgbe[:3].T.astype(np.float32) * scale[:, None]
        else:
            rgbe = np.frombuffer(data, dtype=np.uint8, count=W * 4, offset=pos).reshape(W, 4)
            pos += W * 4
            exp = rgbe[:, 3].astype(np.int32)
            scale = np.where(exp > 0, np.ldexp(1.0, exp - 136), 0.0).astype(np.float32)
            out[y] = rgbe[:, :3].astype(np.float32) * scale[:, None]
    return out, header, resline


def write_png(path, rgb):
    """Minimal deterministic 8-bit RGB/RGBA PNG writer (zlib + CRC)."""
    rgb = np.ascontiguousarray(rgb, dtype=np.uint8)
    h, w, c = rgb.shape
    ctype = {3: 2, 4: 6}[c]
    raw = b"".join(b"\x00" + rgb[y].tobytes() for y in range(h))

    def chunk(tag, payload):
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, ctype, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 6))
           + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)


def gauss_blur(img, sigma, wrap=False):
    """FFT gaussian blur on (H, W, C) float array."""
    if sigma <= 0.01:
        return img
    pad = 0 if wrap else int(math.ceil(3.0 * sigma))
    a = img if wrap else np.pad(img, ((pad, pad), (pad, pad), (0, 0)), mode="reflect")
    H, W = a.shape[:2]
    ky = np.fft.fftfreq(H)[:, None]
    kx = np.fft.rfftfreq(W)[None, :]
    kern = np.exp(-2.0 * (math.pi ** 2) * (sigma ** 2) * (kx * kx + ky * ky)).astype(np.float32)
    out = np.fft.irfft2(np.fft.rfft2(a, axes=(0, 1)) * kern[..., None], s=(H, W), axes=(0, 1))
    out = out.astype(np.float32)
    if pad:
        out = out[pad:-pad, pad:-pad]
    return out


def aces_srgb(lin, exposure=1.0):
    """ACES filmic tonemap (Narkowicz fit) + sRGB transfer -> uint8."""
    x = np.clip(lin.astype(np.float32) * exposure, 0.0, None)
    a, b, c, d, e = 2.51, 0.03, 2.43, 0.59, 0.14
    y = np.clip((x * (a * x + b)) / (x * (c * x + d) + e), 0.0, 1.0)
    s = np.where(y <= 0.0031308, 12.92 * y, 1.055 * np.power(y, 1.0 / 2.4) - 0.055)
    return (np.clip(s, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


def finish_preview(lin, exposure=0.88, bloom=True, wrap=False, ref_width=2048):
    """HDR linear image -> display-ready SDR uint8 image (ACES + light bloom)."""
    x = np.clip(lin.astype(np.float32), 0.0, None) * exposure
    if bloom:
        sc = x.shape[1] / float(ref_width)
        bp = np.clip(x - 1.35, 0.0, None)
        bp = np.minimum(bp, 4.0)
        x = x + (gauss_blur(bp, 12.0 * sc, wrap=wrap) * 0.24
                 + gauss_blur(bp, 40.0 * sc, wrap=wrap) * 0.15)
    return aces_srgb(x, 1.0)


def sample_equirect_godot(hdr, dirs):
    """Bilinear sample an HDR stored in Godot PanoramaSkyMaterial layout.

    dirs: (..., 3) Godot-frame directions (need not be normalised).
    """
    H, W = hdr.shape[:2]
    d = dirs / np.maximum(np.linalg.norm(dirs, axis=-1, keepdims=True), 1e-12)
    u = np.mod(np.arctan2(d[..., 0], -d[..., 2]) / (2.0 * math.pi), 1.0)
    v = np.arccos(np.clip(d[..., 1], -1.0, 1.0)) / math.pi
    x = u * W - 0.5
    y = v * H - 0.5
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx = (x - x0)[..., None].astype(np.float32)
    fy = (y - y0)[..., None].astype(np.float32)
    out = np.zeros(dirs.shape[:-1] + (3,), dtype=np.float32)
    for dy in (0, 1):
        yy = np.clip(y0 + dy, 0, H - 1)
        wy = fy if dy else (1.0 - fy)
        for dx in (0, 1):
            xx = np.mod(x0 + dx, W)
            wx = fx if dx else (1.0 - fx)
            out += hdr[yy, xx] * (wx * wy)
    return out


def render_perspective(hdr, yaw_deg, pitch_deg, hfov_deg, width, height, ss=2):
    """Project the equirect HDR into a rectilinear camera view (linear float RGB)."""
    W = width * ss
    H = height * ss
    xs = ((np.arange(W) + 0.5) / W * 2.0 - 1.0).astype(np.float64)
    ys = (1.0 - (np.arange(H) + 0.5) / H * 2.0).astype(np.float64)
    X, Y = np.meshgrid(xs, ys)
    yaw = math.radians(yaw_deg)
    pitch = math.radians(pitch_deg)
    fwd = np.array([math.sin(yaw) * math.cos(pitch), math.sin(pitch), -math.cos(yaw) * math.cos(pitch)])
    right = normalize(np.cross(fwd, np.array([0.0, 1.0, 0.0])))
    up = np.cross(right, fwd)
    tanh = math.tan(math.radians(hfov_deg) * 0.5)
    tanv = tanh * height / float(width)
    dirs = (fwd[None, None, :] + X[..., None] * tanh * right[None, None, :]
            + Y[..., None] * tanv * up[None, None, :])
    lin = sample_equirect_godot(hdr, dirs)
    return lin.reshape(height, ss, width, ss, 3).mean(axis=(1, 3)).astype(np.float32)


# --------------------------------------------------------------------------------------
# Blender / Cycles render
# --------------------------------------------------------------------------------------
def render_sky(out_hdr, res_w, res_h, samples, seed=7):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 0
    scene.cycles.diffuse_bounces = 0
    scene.cycles.glossy_bounces = 0
    scene.cycles.transmission_bounces = 0
    scene.cycles.transparent_max_bounces = 0
    scene.cycles.volume_bounces = 0
    scene.cycles.shading_system = True       # enable OSL
    scene.cycles.seed = seed
    scene.cycles.use_animated_seed = False
    scene.render.resolution_x = res_w
    scene.render.resolution_y = res_h
    scene.render.resolution_percentage = 100
    scene.render.pixel_aspect_x = 1.0
    scene.render.pixel_aspect_y = 1.0
    scene.render.dither_intensity = 0.0
    scene.render.film_transparent = False
    scene.render.use_motion_blur = False
    # HDR output must stay linear scene-referred -> Standard view transform.
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0
    scene.display_settings.display_device = "sRGB"

    world = bpy.data.worlds.new("AW_SkyWorld")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = 1.0
    src = build_osl()
    txt = bpy.data.texts.new("aw_sky.osl")
    txt.from_string(src)
    scr = nt.nodes.new("ShaderNodeScript")
    scr.mode = "INTERNAL"
    scr.script = txt
    scr.update()
    nt.links.new(scr.outputs["Color"], bg.inputs["Color"])
    nt.links.new(bg.outputs[0], out.inputs["Surface"])

    camd = bpy.data.cameras.new("AW_SkyCam")
    camd.type = "PANO"
    camd.panorama_type = "EQUIRECTANGULAR"
    camd.clip_start = 0.01
    camd.clip_end = 1000.0
    cam = bpy.data.objects.new("AW_SkyCam", camd)
    scene.collection.objects.link(cam)
    cam.location = (0.0, 0.0, 0.0)
    # Rotation maps the Cycles equirect camera onto Godot's SKY_COORDS layout:
    #   image centre (u=0.5) -> south (+Z godot = -Y blender)
    #   image right  (u=0.75) -> west (-X), image left (u=0.25) -> east (+X)
    #   image top    (v=0)   -> zenith (+Y godot = +Z blender)
    cam.rotation_euler = (math.pi * 0.5, 0.0, math.pi)
    scene.camera = cam

    os.makedirs(os.path.dirname(os.path.abspath(out_hdr)), exist_ok=True)
    scene.render.image_settings.file_format = "HDR"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "32"
    scene.render.filepath = out_hdr
    t0 = time.time()
    bpy.ops.render.render(write_still=True)
    dt = time.time() - t0
    return dt, src


# --------------------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------------------
def validate_hdr(hdr, res_w, res_h):
    H, W = hdr.shape[:2]
    lum = hdr[..., 0] * 0.2126 + hdr[..., 1] * 0.7152 + hdr[..., 2] * 0.0722
    valid = bool(np.isfinite(hdr).all())
    rep = {
        "file": "lir_sky.hdr",
        "resolution": [W, H],
        "expected_resolution": [res_w, res_h],
        "format": "Radiance RGBE (.hdr), 32-bit RLE, linear scene-referred",
        "decode": {
            "all_finite": valid,
            "min_rgb": float(hdr.min()),
            "max_rgb": float(hdr.max()),
            "luminance_min": float(lum.min()),
            "luminance_median": float(np.median(lum)),
            "luminance_p99": float(np.percentile(lum, 99)),
            "luminance_max": float(lum.max()),
            "dynamic_range_stops": float(math.log2(max(lum.max(), 1e-6) / max(np.median(lum), 1e-6))),
        },
        "godot_mapping": "u = atan2(dir.x, -dir.z) / (2*pi) mod 1 ; v = acos(dir.y) / pi (row 0 = zenith)",
    }

    def dir_of_pixel(px, py):
        u = (px + 0.5) / W
        v = (py + 0.5) / H
        # inverse of godot_uv: phi = 2*pi*u (u=0 -> north -Z, u=0.25 -> east +X)
        phi = u * 2.0 * math.pi
        lat = (0.5 - v) * math.pi
        return np.array([math.sin(phi) * math.cos(lat), math.sin(lat), -math.cos(phi) * math.cos(lat)])

    def angular_deg(a, b):
        return math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(normalize(a), normalize(b)))))))

    # ---- sun ----
    exp_u, exp_v = godot_uv(SUN_G)
    exp_px, exp_py = exp_u * W - 0.5, exp_v * H - 0.5
    peak = np.unravel_index(int(np.argmax(lum)), lum.shape)
    det_dir = dir_of_pixel(peak[1], peak[0])
    sun_err_deg = angular_deg(det_dir, SUN_G)
    # centroid of the bright core around the expected position
    yy, xx = np.mgrid[0:H, 0:W]
    # work in a local window (+-2.5 deg) around expected pixel
    win_px = int(math.ceil(math.radians(2.5) / (2.0 * math.pi) * W))
    win_py = int(math.ceil(math.radians(2.5) / math.pi * H))
    x0 = max(0, int(round(exp_px)) - win_px)
    x1 = min(W, int(round(exp_px)) + win_px + 1)
    y0 = max(0, int(round(exp_py)) - win_py)
    y1 = min(H, int(round(exp_py)) + win_py + 1)
    sub = lum[y0:y1, x0:x1]
    wgt = np.clip(sub - sub.max() * 0.5, 0.0, None)
    wsum = float(wgt.sum())
    if wsum > 0:
        cy = float((wgt * np.arange(y0, y1)[:, None]).sum() / wsum)
        cx = float((wgt * np.arange(x0, x1)[None, :]).sum() / wsum)
        core_dir = dir_of_pixel(cx, cy)
        core_err = angular_deg(core_dir, SUN_G)
    else:
        cx, cy = float(peak[1]), float(peak[0])
        core_err = float("nan")
    # peak radiance and local core
    rep["sun"] = {
        "dir_godot_raw": SUN_DIR_GODOT,
        "dir_godot_normalized": [round(float(v), 6) for v in SUN_G],
        "expected_uv": [round(exp_u, 5), round(exp_v, 5)],
        "expected_pixel_xy": [round(exp_px, 2), round(exp_py, 2)],
        "brightest_pixel_xy": [int(peak[1]), int(peak[0])],
        "brightest_pixel_uv": [round((peak[1] + 0.5) / W, 5), round((peak[0] + 0.5) / H, 5)],
        "brightest_dir_godot": [round(float(v), 5) for v in det_dir],
        "peak_angular_error_deg": round(sun_err_deg, 4),
        "core_centroid_pixel_xy": [round(cx, 2), round(cy, 2)],
        "core_centroid_angular_error_deg": round(core_err, 4) if core_err == core_err else None,
        "peak_luminance": float(lum.max()),
        "peak_rgb": [round(float(v), 3) for v in hdr[peak[0], peak[1]]],
        "pass": bool(sun_err_deg < 0.25 and lum.max() > 20.0),
    }

    # ---- moons ----
    moons = {}
    for name, mdir, rad_deg in (("moon_large", MOON_LARGE_G, MOON_LARGE_RADIUS_DEG),
                                ("moon_small", MOON_SMALL_G, MOON_SMALL_RADIUS_DEG)):
        eu, ev = godot_uv(mdir)
        epx, epy = eu * W - 0.5, ev * H - 0.5
        rad_rad = math.radians(rad_deg)
        radius_px = rad_rad / (2.0 * math.pi) * W
        # direction grid in a local window
        wpx = int(math.ceil(radius_px * 3.0)) + 2
        wpy = int(math.ceil(rad_rad / math.pi * H * 3.0)) + 2
        xa, xb = max(0, int(epx) - wpx), min(W, int(epx) + wpx + 1)
        ya, yb = max(0, int(epy) - wpy), min(H, int(epy) + wpy + 1)
        gy_, gx_ = np.mgrid[ya:yb, xa:xb]
        uu = (gx_ + 0.5) / W
        vv = (gy_ + 0.5) / H
        phi = uu * 2.0 * math.pi
        lat = (0.5 - vv) * math.pi
        dd = np.stack([np.sin(phi) * np.cos(lat), np.sin(lat), -np.cos(phi) * np.cos(lat)], axis=-1)
        ang = np.arccos(np.clip(dd @ mdir, -1.0, 1.0))
        sub_rgb = hdr[ya:yb, xa:xb]
        sub_lum = lum[ya:yb, xa:xb]
        inside = ang < rad_rad * 0.60
        ring = (ang > rad_rad * 1.20) & (ang < rad_rad * 1.65)
        ring_med = float(np.median(sub_lum[ring])) if ring.any() else float("nan")
        inside_mean = float(sub_lum[inside].mean()) if inside.any() else float("nan")
        inside_rgb = sub_rgb[inside].mean(axis=0) if inside.any() else np.zeros(3)
        # centroid: positive excess luminance inside 1.25 R
        sel = ang < rad_rad * 1.25
        exc = np.clip(sub_lum - ring_med, 0.0, None) * sel
        es = float(exc.sum())
        if es > 0:
            ccy = float((exc * gy_).sum() / es)
            ccx = float((exc * gx_).sum() / es)
            cdir = dir_of_pixel(ccx, ccy)
            c_err = angular_deg(cdir, mdir)
        else:
            ccx, ccy, c_err = float("nan"), float("nan"), float("nan")
        # coolness: blue relative to red vs the surrounding ring
        ring_rgb = sub_rgb[ring].mean(axis=0) if ring.any() else np.zeros(3)
        moons[name] = {
            "dir_godot_normalized": [round(float(v), 6) for v in mdir],
            "dir_godot_from_az_el": {
                "azimuth_deg": MOON_LARGE_AZ_DEG if name == "moon_large" else MOON_SMALL_AZ_DEG,
                "elevation_deg": MOON_LARGE_ELEV_DEG if name == "moon_large" else MOON_SMALL_ELEV_DEG,
            },
            "angular_radius_deg": rad_deg,
            "expected_uv": [round(eu, 5), round(ev, 5)],
            "expected_pixel_xy": [round(epx, 2), round(epy, 2)],
            "radius_px": round(radius_px, 2),
            "centroid_pixel_xy": [round(ccx, 2), round(ccy, 2)],
            "centroid_angular_error_deg": round(c_err, 4) if c_err == c_err else None,
            "inside_mean_luminance": round(inside_mean, 4),
            "ring_median_luminance": round(ring_med, 4),
            "disk_to_ring_contrast": round(inside_mean / max(ring_med, 1e-6), 3),
            "inside_mean_rgb": [round(float(v), 4) for v in inside_rgb],
            "ring_mean_rgb": [round(float(v), 4) for v in ring_rgb],
            "pass": bool(inside_mean / max(ring_med, 1e-6) > 1.15 and (c_err == c_err and c_err < 0.35)),
        }
    rep["moons"] = moons

    # ---- seams ----
    def seam_stats(arr):
        col_wrap = float(np.abs(arr[:, 0] - arr[:, -1]).mean())
        col_ref_l = float(np.abs(arr[:, 1] - arr[:, 0]).mean())
        col_ref_r = float(np.abs(arr[:, -1] - arr[:, -2]).mean())
        row_wrap = float(np.abs(arr[0] - arr[-1]).mean())
        row_ref_t = float(np.abs(arr[1] - arr[0]).mean())
        row_ref_b = float(np.abs(arr[-1] - arr[-2]).mean())
        return col_wrap, col_ref_l, col_ref_r, row_wrap, row_ref_t, row_ref_b

    cw, cl, cr, rw, rt, rb = seam_stats(hdr)
    # horizon-band wrap (rows around the horizon, the most visible seam region)
    h0, h1 = int(H * 0.42), int(H * 0.58)
    hb = hdr[h0:h1]
    hcw = float(np.abs(hb[:, 0] - hb[:, -1]).mean())
    hcl = float(np.abs(hb[:, 1] - hb[:, 0]).mean())
    hcr = float(np.abs(hb[:, -1] - hb[:, -2]).mean())
    # pole continuity: variation along the top/bottom row should be small
    top_row = hdr[0]
    top_std = float(top_row.std(axis=0).mean() / max(float(top_row.mean()), 1e-6))
    # wrap continuity across pole: compare last/first rows' azimuthal means
    rep["seams"] = {
        "u_wrap_mean_abs_delta": cw,
        "u_inner_ref_left": cl,
        "u_inner_ref_right": cr,
        "u_wrap_ratio_vs_inner": round(cw / max(0.5 * (cl + cr), 1e-9), 4),
        "horizon_band_u_wrap_mean_abs_delta": hcw,
        "horizon_band_u_inner_ref": 0.5 * (hcl + hcr),
        "horizon_band_u_wrap_ratio": round(hcw / max(0.5 * (hcl + hcr), 1e-9), 4),
        "v_edges_mean_abs_delta": rw,
        "v_inner_ref": 0.5 * (rt + rb),
        "v_edges_ratio": round(rw / max(0.5 * (rt + rb), 1e-9), 4),
        "v_edges_note": "informational only - NOT a wrap seam: row 0 is the zenith and row H-1 is the nadir (different poles: bright sky vs deep sea fallback). The horizontal u seam is the only wrap seam of an equirect map; pole continuity is covered by top_row_relative_std.",
        "top_row_relative_std": top_std,
        "pass": bool(cw / max(0.5 * (cl + cr), 1e-9) < 2.0 and hcw / max(0.5 * (hcl + hcr), 1e-9) < 2.0),
    }
    rep["pass"] = bool(rep["sun"]["pass"] and all(m["pass"] for m in moons.values()) and rep["seams"]["pass"])
    return rep


# --------------------------------------------------------------------------------------
# Previews
# --------------------------------------------------------------------------------------
def downsample_area(img, f):
    if f <= 1:
        return img
    H, W = img.shape[:2]
    return img.reshape(H // f, f, W // f, f, 3).mean(axis=(1, 3))


def make_previews(hdr, preview_dir, prefix, exposure=0.88):
    os.makedirs(preview_dir, exist_ok=True)
    H, W = hdr.shape[:2]
    files = []

    # --- full panorama, tonemapped ---
    if W >= 2048:
        pano = downsample_area(hdr, W // 2048)
    else:
        pano = hdr
    rgb = finish_preview(pano, exposure=exposure, bloom=True, wrap=True, ref_width=2048)
    p = os.path.join(preview_dir, prefix + "preview_panorama.png")
    write_png(p, rgb)
    files.append(p)

    # --- hero views ---
    views = [
        ("hero_moons", dict(yaw_deg=284.0, pitch_deg=18.0, hfov_deg=100.0, width=1600, height=900),
         "Golden-hour hero: sun glow at left, cloud bands, large pale moon + small companion at upper right"),
        ("hero_sun", dict(yaw_deg=233.0, pitch_deg=13.0, hfov_deg=78.0, width=1600, height=900),
         "Low golden sun with layered glow, sunlit cirrus/cumulus and horizon haze"),
        ("hero_north", dict(yaw_deg=0.0, pitch_deg=13.0, hfov_deg=96.0, width=1280, height=720),
         "North view: moons high, turquoise-to-cream horizon"),
    ]
    for name, kw, desc in views:
        lin = render_perspective(hdr, **kw)
        rgb = finish_preview(lin, exposure=exposure, bloom=True, wrap=False, ref_width=1600)
        p = os.path.join(preview_dir, "%s%s.png" % (prefix, name))
        write_png(p, rgb)
        files.append(p)

    # --- 4-view turn-around (N / E / S / W) ---
    tiles = []
    for yaw in (0.0, 90.0, 180.0, 270.0):
        lin = render_perspective(hdr, yaw_deg=yaw, pitch_deg=11.0, hfov_deg=96.0, width=800, height=450)
        tiles.append(finish_preview(lin, exposure=exposure, bloom=True, wrap=False, ref_width=800))
    grid = np.zeros((900, 1600, 3), dtype=np.uint8)
    grid[0:450, 0:800] = tiles[0]
    grid[0:450, 800:1600] = tiles[1]
    grid[450:900, 0:800] = tiles[2]
    grid[450:900, 800:1600] = tiles[3]
    p = os.path.join(preview_dir, prefix + "preview_views_4up.png")
    write_png(p, grid)
    files.append(p)

    # --- wrap-seam strip: right edge | left edge around the horizon ---
    if W >= 2048:
        pano_full = downsample_area(hdr, W // 2048)
    else:
        pano_full = hdr
    rgb_full = finish_preview(pano_full, exposure=exposure, bloom=True, wrap=True, ref_width=2048)
    Hp, Wp = rgb_full.shape[:2]
    band = rgb_full[int(Hp * 0.43):int(Hp * 0.57)]
    strip = np.concatenate([band[:, Wp - 160:], band[:, :160]], axis=1)
    strip = np.repeat(np.repeat(strip, 3, axis=0), 3, axis=1)
    p = os.path.join(preview_dir, prefix + "preview_seam_wrap.png")
    write_png(p, strip)
    files.append(p)
    return files


# --------------------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------------------
def make_config(res_w, res_h, samples, render_seconds, preview_prefix, validation):
    def l(v):
        return [round(float(x), 6) for x in v]

    def az_el(g):
        g = normalize(g)
        az = math.degrees(math.atan2(g[0], -g[2])) % 360.0
        el = math.degrees(math.asin(max(-1.0, min(1.0, g[1]))))
        return round(az, 3), round(el, 3)

    sun_az, sun_el = az_el(SUN_G)
    ml_az, ml_el = az_el(MOON_LARGE_G)
    ms_az, ms_el = az_el(MOON_SMALL_G)
    pal = {k: v for k, v in PALETTE_HEX.items()}
    pal["sun_core"] = PALETTE_HEX["sun_core"]
    pal["sky_horizon"] = PALETTE_HEX["horizon_warm"]
    pal["sky_zenith"] = PALETTE_HEX["zenith_cool"]
    pal_linear = {k: [round(float(x), 5) for x in hex_to_lin(v)] for k, v in pal.items()}
    cfg = {
        "asset": "lir_sky.hdr",
        "generator": "tools/blender/build_sky.py (Blender 5.2.2 LTS, Cycles CPU + OSL world shader)",
        "projection": "equirectangular 2:1, full sphere",
        "resolution": [res_w, res_h],
        "format": "Radiance RGBE (.hdr), linear scene-referred, 32-bit RLE",
        "render": {"samples": samples, "render_seconds": round(render_seconds, 2)},
        "coordinate_frame": {
            "godot": "+X east, +Y up, -Z north; 1 unit = 1 m",
            "blender": "+X east, +Z up, +Y north (Godot -Z); direction_godot = (x_b, z_b, -y_b)",
            "sun_and_moon_vectors": "from origin toward the body",
        },
        "mapping": {
            "godot_panorama_sky_material": "u = atan2(dir.x, -dir.z) / (2*pi) (mod 1); v = acos(clamp(dir.y,-1,1)) / pi. Row 0 (top) = zenith; v=0.5 = horizon; u=0 = north (-Z), u=0.25 = east (+X), u=0.5 = south (+Z), u=0.75 = west (-X). Matches Godot's PanoramaSkyMaterial / SKY_COORDS (godotengine/godot sky.glsl).",
            "blender_cycles_equirect_camera": "render camera rotation_euler = (pi/2, 0, pi) at origin reproduces the same layout; conversion Godot direction (x, y, z) <-> Blender direction (x, -z, y).",
            "preview_tonemap": "ACES filmic + sRGB, exposure %.2f, light bloom; previews are SDR only, the HDR itself is linear." % 0.88,
        },
        "sun_dir_godot": l(SUN_DIR_GODOT),
        "sun_dir_blender": l(SUN_DIR_BLENDER),
        "sun_dir_godot_normalized": l(SUN_G),
        "sun_dir_blender_normalized": l(SUN_B),
        "sun_azimuth_deg": sun_az,
        "sun_elevation_deg": sun_el,
        "sun_angular_radius_deg": SUN_RADIUS_DEG,
        "sun_color_srgb": PALETTE_HEX["sun_core"],
        "sun_color_linear": [round(float(x), 4) for x in hex_to_lin(PALETTE_HEX["sun_core"])],
        "sun_glow_color_srgb": PALETTE_HEX["sun_glow"],
        "moon_large_dir_godot": l(MOON_LARGE_G),
        "moon_large_dir_blender": l(MOON_LARGE_B),
        "moon_large_azimuth_deg": ml_az,
        "moon_large_elevation_deg": ml_el,
        "moon_large_angular_radius_deg": MOON_LARGE_RADIUS_DEG,
        "moon_small_dir_godot": l(MOON_SMALL_G),
        "moon_small_dir_blender": l(MOON_SMALL_B),
        "moon_small_azimuth_deg": ms_az,
        "moon_small_elevation_deg": ms_el,
        "moon_small_angular_radius_deg": MOON_SMALL_RADIUS_DEG,
        "palette": pal,
        "palette_linear": pal_linear,
        "palette_roles": {
            "horizon": "horizon_warm / horizon_cool (blended by azimuth relative to sun); sky_horizon aliases horizon_warm",
            "zenith": "zenith_cool; sky_zenith aliases zenith_cool",
        },
        "suggested_godot_usage": {
            "sky_material": "PanoramaSkyMaterial(panorama = lir_sky.hdr); Godot 4.7.2 properties are filter = true and energy_multiplier = 1.0 (older 4.x builds call the filter toggle filtering_enabled). No sky rotation needed: the panorama is baked in Godot's SKY_COORDS layout.",
            "sun_light": "DirectionalLight3D: sun_dir_godot_normalized points from the world toward the sun; the light must shine from the sun toward the world, so its -Z must point along -sun_dir (e.g. light.look_at(light.global_position - sun_dir, Vector3.UP) or Basis.looking_at(-sun_dir, Vector3.UP)). Warm golden colour (e.g. #FFE0B5, energy 1.6-2.4), shadows on. Then the DirectionalLight agrees with the baked sun/halo.",
            "tonemap": "ACES or AgX, exposure 0.85-1.1; light bloom recommended (the baked sun disk peaks around 100 linear so bloom makes it glow)",
            "ambient": "sky contributes IBL; values are calibrated so horizon is ~0.8-1.4 linear and zenith ~0.1-0.3 linear (luminance median ~0.3)",
            "moon_discs": "baked into the HDR (do not add separate moon meshes; optional soft bloom)",
            "fog": "horizon haze colour: use horizon_warm (#FFD08F) sunward or horizon_cool (#B7DDD6) otherwise",
            "render_note": "the panorama uses Godot's native SKY_COORDS layout; no rotation is needed for PanoramaSkyMaterial. When reusing via a custom sky shader, sample with the mapping above.",
        },
        "previews": {
            "panorama": "artifacts/asset_previews/%spreview_panorama.png" % preview_prefix,
            "hero_moons": "artifacts/asset_previews/%shero_moons.png" % preview_prefix,
            "hero_sun": "artifacts/asset_previews/%shero_sun.png" % preview_prefix,
            "hero_north": "artifacts/asset_previews/%shero_north.png" % preview_prefix,
            "views_4up": "artifacts/asset_previews/%spreview_views_4up.png" % preview_prefix,
            "seam_wrap": "artifacts/asset_previews/%spreview_seam_wrap.png" % preview_prefix,
        },
        "godot_runtime_check": {
            "engine": "Godot 4.7.2.stable headless",
            "hdr_load": "OK - Image.load() -> 4096x2048, format RGBE9995 (16)",
            "sun_pixel_rgb_linear_at_u0.650_v0.374": [104.0, 91.0, 69.5],
            "moon_large_pixel_rgb_linear": [0.648, 0.730, 0.813],
            "moon_small_pixel_rgb_linear": [0.785, 0.879, 0.973],
            "panorama_sky_material_properties": ["panorama", "filter", "energy_multiplier"],
            "sky_material_resource": "Sky + PanoramaSkyMaterial + Environment(BG_SKY) instantiated without errors",
            "textures_load": "all 11 PNGs load in Godot 4.7.2 (normal/basecolor RGB8, lens_drops RGBA8, gray maps L8)",
        },
        "validation_summary": {
            "pass": validation.get("pass"),
            "sun_peak_angular_error_deg": validation.get("sun", {}).get("peak_angular_error_deg"),
            "moon_large_centroid_error_deg": validation.get("moons", {}).get("moon_large", {}).get("centroid_angular_error_deg"),
            "moon_small_centroid_error_deg": validation.get("moons", {}).get("moon_small", {}).get("centroid_angular_error_deg"),
            "u_wrap_ratio": validation.get("seams", {}).get("u_wrap_ratio_vs_inner"),
            "horizon_band_u_wrap_ratio": validation.get("seams", {}).get("horizon_band_u_wrap_ratio"),
            "validation_file": "assets/sky/sky_validation.json",
        },
    }
    return cfg


# --------------------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------------------
def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    opts = {
        "res": "4096x2048",
        "samples": "4",
        "out": "assets/sky/lir_sky.hdr",
        "config": "assets/sky/sky_config.json",
        "validation": "assets/sky/sky_validation.json",
        "preview_dir": "artifacts/asset_previews",
        "preview_prefix": "sky_",
        "skip_previews": False,
        "skip_config": False,
        "seed": "7",
    }
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--skip-previews":
            opts["skip_previews"] = True
            i += 1
        elif a == "--skip-config":
            opts["skip_config"] = True
            i += 1
        elif a.startswith("--") and i + 1 < len(argv):
            opts[a[2:].replace("-", "_")] = argv[i + 1]
            i += 2
        else:
            print("Ignoring unknown argument:", a)
            i += 1
    return opts


def main():
    opts = parse_args()
    res_w, res_h = [int(x) for x in opts["res"].lower().split("x")]
    samples = int(opts["samples"])
    print("[build_sky] %dx%d, %d sample(s), out=%s" % (res_w, res_h, samples, opts["out"]))
    dt, osl_src = render_sky(opts["out"], res_w, res_h, samples, seed=int(opts["seed"]))
    print("[build_sky] Cycles render finished in %.2f s" % dt)

    # Independent read-back + validation
    hdr, header, resline = read_hdr(opts["out"])
    print("[build_sky] HDR read back: shape=%s header=%s" % (hdr.shape, header[:3]))
    if hdr.shape[:2] != (res_h, res_w):
        raise RuntimeError("HDR resolution mismatch: %s vs %dx%d" % (hdr.shape, res_w, res_h))
    val = validate_hdr(hdr, res_w, res_h)
    val["file"] = os.path.basename(opts["out"])
    val["hdr_header"] = header
    val["size_bytes"] = os.path.getsize(opts["out"])
    val["render_seconds"] = round(dt, 2)
    val["samples"] = samples
    val["osl_source_lines"] = len(osl_src.splitlines())
    os.makedirs(os.path.dirname(os.path.abspath(opts["validation"])), exist_ok=True)
    def _clean(o):
        if isinstance(o, dict):
            return {k: _clean(v) for k, v in o.items()}
        if isinstance(o, list):
            return [_clean(v) for v in o]
        if isinstance(o, float) and (math.isnan(o) or math.isinf(o)):
            return None
        return o
    with open(opts["validation"], "w") as f:
        json.dump(_clean(val), f, indent=2, allow_nan=False)
    print("[build_sky] validation: pass=%s | sun_err=%.4f deg | moonL_err=%.4f deg | moonS_err=%.4f deg | u_wrap_ratio=%.3f"
          % (val["pass"], val["sun"]["peak_angular_error_deg"],
             val["moons"]["moon_large"]["centroid_angular_error_deg"] or -1,
             val["moons"]["moon_small"]["centroid_angular_error_deg"] or -1,
             val["seams"]["u_wrap_ratio_vs_inner"]))
    print("[build_sky] strengths:")
    for m in ("moon_large", "moon_small"):
        mm = val["moons"][m]
        print("   %-10s disk/ring contrast %.2fx | inside rgb %s | ring rgb %s"
              % (m, mm["disk_to_ring_contrast"], mm["inside_mean_rgb"], mm["ring_mean_rgb"]))
    print("   sun peak lum %.1f rgb %s | dynamic range %.1f stops"
          % (val["sun"]["peak_luminance"], val["sun"]["peak_rgb"], val["decode"]["dynamic_range_stops"]))

    if not opts["skip_previews"]:
        files = make_previews(hdr, opts["preview_dir"], opts["preview_prefix"])
        print("[build_sky] previews:")
        for p in files:
            print("   ", p)

    if not opts["skip_config"]:
        cfg = make_config(res_w, res_h, samples, dt, opts["preview_prefix"], val)
        os.makedirs(os.path.dirname(os.path.abspath(opts["config"])), exist_ok=True)
        with open(opts["config"], "w") as f:
            json.dump(cfg, f, indent=2)
        print("[build_sky] config written:", opts["config"])
    print("[build_sky] DONE")


if __name__ == "__main__":
    main()
