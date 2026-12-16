#!/usr/bin/env python3
"""Post-process AETHERWAKE structures previews: clearance diagrams + contact sheet."""
import os, math
from PIL import Image, ImageDraw, ImageFont

ROOT = "/Users/caboe/project/future_boat"
PV = os.path.join(ROOT, "artifacts", "asset_previews")
FONT_B = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
FONT_R = "/System/Library/Fonts/Supplemental/Arial.ttf"
CYAN = (54, 242, 255)
WARM = (255, 224, 181)
WHITE = (240, 246, 247)
RED = (255, 120, 100)


def font(size, bold=True):
    try:
        return ImageFont.truetype(FONT_B if bold else FONT_R, size)
    except Exception:
        return ImageFont.load_default()


def label(d, xy, txt, f, fill=WHITE, anchor="la", stroke=2, stroke_fill=(0, 0, 0)):
    d.text(xy, txt, font=f, fill=fill, anchor=anchor, stroke_width=stroke, stroke_fill=stroke_fill)


def dashed_line(d, p0, p1, fill, width=3, dash=10, gap=7):
    x0, y0 = p0; x1, y1 = p1
    L = math.hypot(x1 - x0, y1 - y0)
    if L < 1:
        return
    ux, uy = (x1 - x0) / L, (y1 - y0) / L
    pos = 0.0
    while pos < L:
        e = min(pos + dash, L)
        d.line([(x0 + ux * pos, y0 + uy * pos), (x0 + ux * e, y0 + uy * e)], fill=fill, width=width)
        pos += dash + gap


def dashed_rect(d, box, fill, width=3, dash=12, gap=8):
    x0, y0, x1, y1 = box
    dashed_line(d, (x0, y0), (x1, y0), fill, width, dash, gap)
    dashed_line(d, (x1, y0), (x1, y1), fill, width, dash, gap)
    dashed_line(d, (x1, y1), (x0, y1), fill, width, dash, gap)
    dashed_line(d, (x0, y1), (x0, y0), fill, width, dash, gap)


def arrow(d, p0, p1, fill, width=3, head=13, ends="both"):
    x0, y0 = p0; x1, y1 = p1
    d.line([p0, p1], fill=fill, width=width)
    ang = math.atan2(y1 - y0, x1 - x0)
    for a in (ang + 2.6, ang - 2.6):
        d.line([(x1, y1), (x1 + head * math.cos(a), y1 + head * math.sin(a))], fill=fill, width=width)
    if ends == "both":
        for a in (ang + 2.6, ang - 2.6):
            d.line([(x0, y0), (x0 + head * math.cos(a), y0 + head * math.sin(a))], fill=fill, width=width)


def bars(img, title, subtitle, foot_lines, title_h=92, foot_h=92):
    ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    W, H = img.size
    d.rectangle([0, 0, W, title_h - 6], fill=(6, 15, 21, 235))
    d.rectangle([0, title_h - 6, W, title_h - 3], fill=(54, 242, 255, 255))
    label(d, (26, 16), title, font(29), fill=(250, 253, 253, 255), stroke=0)
    label(d, (26, 54), subtitle, font(17, False), fill=(168, 208, 214, 255), stroke=0)
    d.rectangle([0, H - foot_h, W, H], fill=(6, 15, 21, 235))
    d.rectangle([0, H - foot_h, W, H - foot_h + 3], fill=(54, 242, 255, 255))
    f = font(15, False)
    for i, ln in enumerate(foot_lines):
        d.text((26, H - foot_h + 18 + i * 28), ln, font=f, fill=(225, 238, 240, 255))
    img.alpha_composite(ov)


def make_clearance_rib():
    src = os.path.join(PV, "structures_rib_arch_ortho.png")
    img = Image.open(src).convert("RGBA")
    W, H = img.size
    scale = 68.0 / W
    left, top = -34.0, 47.5
    X = lambda x, z: ((x - left) / scale, (top - z) / scale)
    ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    f_big = font(36); f_mid = font(24); f_sm = font(19); f_tiny = font(15, False)
    # waterline
    dashed_line(d, X(-31.5, 0), X(31.5, 0), (225, 242, 246, 170), 2, 8, 8)
    label(d, X(-33.6, 1.0), "Wasserlinie z = 0", f_tiny, fill=(235, 246, 248, 240), anchor="lb", stroke=1)
    # free clear box 36 x 26
    b0 = X(-18, 0); b1 = X(18, 26)
    box = (b0[0], b1[1], b1[0], b0[1])
    d.rectangle(box, fill=(54, 242, 255, 48))
    dashed_rect(d, box, (54, 242, 255, 255), 4, 14, 9)
    # 30 m boat corridor
    c0 = X(-15, 0); c1 = X(15, 26)
    dashed_rect(d, (c0[0], c1[1], c1[0], c0[1]), (255, 224, 181, 245), 2, 8, 7)
    # labels in box
    label(d, X(0, 17.6), "FREIE ÖFFNUNG", f_big, fill=(255, 255, 255, 255), anchor="mm", stroke=3)
    label(d, X(0, 13.7), "36,0 m × 26,0 m", f_big, fill=(130, 250, 255, 255), anchor="mm", stroke=3)
    label(d, X(0, 9.9), "geprüft über die volle Tiefe  |y| ≤ 5 m", f_mid, fill=(245, 252, 252, 255), anchor="mm", stroke=2)
    label(d, X(0, 6.7), "30-m-Boot-Korridor: |x| ≤ 15 m  (3,0 m Reserve je Seite)", f_sm, fill=(255, 230, 195, 255), anchor="mm", stroke=2)
    # haunch + crown markers
    for sx in (-18, 18):
        p = X(sx, 26)
        d.ellipse([p[0] - 6, p[1] - 6, p[0] + 6, p[1] + 6], outline=(255, 255, 255, 255), width=3)
    label(d, X(-17.3, 23.3), "● lichte Mindesthöhe 26,0 m bei |x| = 18", f_tiny, fill=WARM + (255,), anchor="lm", stroke=2)
    arrow(d, X(0, 26.2), X(0, 28.35), (255, 224, 181, 255), 2, 9)
    label(d, X(0.9, 27.2), "Scheitel 28,5 m", f_tiny, fill=WARM + (255,), anchor="lm", stroke=2)
    # outer dims
    dimz = 36.2
    arrow(d, X(-27, dimz), X(27, dimz), WHITE, 3, 12)
    label(d, X(0, dimz + 0.4), "Außen-Spannweite 54,0 m", f_mid, fill=WHITE, anchor="mb", stroke=2)
    dashed_line(d, X(-27, 31.0), X(-27, dimz + 0.6), (255, 255, 255, 120), 2, 5, 5)
    dashed_line(d, X(27, 31.0), X(27, dimz + 0.6), (255, 255, 255, 120), 2, 5, 5)
    arrow(d, X(29.2, -8), X(29.2, 32), WHITE, 3, 12)
    label(d, X(33.6, 32.5), "Höhe 32,0 m", font(22), fill=WHITE, anchor="rb", stroke=2)
    dashed_line(d, X(27.3, 32), X(29.8, 32), (255, 255, 255, 120), 2, 5, 5)
    dashed_line(d, X(27.3, -8), X(29.8, -8), (255, 255, 255, 120), 2, 5, 5)
    # opening width marker below waterline
    arrow(d, X(-18, -2.6), X(18, -2.6), (130, 250, 255, 255), 3, 12)
    label(d, X(0, -2.6), "lichte Breite 36,0 m", f_mid, fill=(130, 250, 255, 255), anchor="mm", stroke=3)
    dashed_line(d, X(-18, 0), X(-18, -2.6), (130, 250, 255, 160), 2, 5, 5)
    dashed_line(d, X(18, 0), X(18, -2.6), (130, 250, 255, 160), 2, 5, 5)
    img.alpha_composite(ov)
    bars(img, "rib_arch — Knochenbogen (G1)  ·  Öffnungsnachweis",
         "Orthogonale Vorderansicht (+Y)  ·  Außen 54,0 × 10,0 × 32,0 m  ·  Tiefe 10,0 m  ·  Kollision nur an den Beinen |x| ≥ 18,0 m",
         ["SAT-Test auf exportierten GLB-Daten: 0 Dreiecke im freien Quader |x| ≤ 18, z ∈ [0, 26], alle y (visuell & Kollision).",
          "Gemessen: Breite 36,00 m, Mindesthöhe 26,00 m bei |x| = 18, Scheitel 28,50 m, 30-m-Korridor frei (3,0 m Reserve)."])
    out = os.path.join(PV, "structures_rib_arch_clearance.png")
    img.convert("RGB").save(out)
    print("wrote", out)


def make_clearance_gate():
    src = os.path.join(PV, "structures_start_gate_ortho.png")
    img = Image.open(src).convert("RGBA")
    W, H = img.size
    scale = 40.0 / W
    left, top = -20.0, 25.6
    X = lambda x, z: ((x - left) / scale, (top - z) / scale)
    ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    f_big = font(36); f_mid = font(24); f_sm = font(19); f_tiny = font(15, False)
    dashed_line(d, X(-19.5, 0), X(19.5, 0), (225, 242, 246, 170), 2, 8, 8)
    label(d, X(-19.7, 0.55), "Wasserlinie z = 0", f_tiny, fill=(235, 246, 248, 240), anchor="lb", stroke=1)
    b0 = X(-11, 0); b1 = X(11, 8)
    box = (b0[0], b1[1], b1[0], b0[1])
    d.rectangle(box, fill=(54, 242, 255, 52))
    dashed_rect(d, box, (54, 242, 255, 255), 4, 14, 9)
    label(d, X(0, 5.35), "FREIE ÖFFNUNG", f_big, fill=(255, 255, 255, 255), anchor="mm", stroke=3)
    label(d, X(0, 3.55), "22,0 m × 8,0 m", f_big, fill=(130, 250, 255, 255), anchor="mm", stroke=3)
    label(d, X(0, 1.55), "geprüft über die volle Tiefe  |y| ≤ 2,5 m", f_mid, fill=(245, 252, 252, 255), anchor="mm", stroke=2)
    dimz = 13.6
    arrow(d, X(-14, dimz), X(14, dimz), WHITE, 3, 12)
    label(d, X(0, dimz + 0.4), "Außen 28,0 m", f_mid, fill=WHITE, anchor="mb", stroke=2)
    dashed_line(d, X(-14, 12.2), X(-14, dimz + 0.6), (255, 255, 255, 120), 2, 5, 5)
    dashed_line(d, X(14, 12.2), X(14, dimz + 0.6), (255, 255, 255, 120), 2, 5, 5)
    arrow(d, X(16.4, -1.6), X(16.4, 12), WHITE, 3, 12)
    label(d, X(16.4, 12.6), "Höhe 12,0 m", f_mid, fill=WHITE, anchor="mb", stroke=2)
    dashed_line(d, X(14.2, 12.0), X(17.0, 12.0), (255, 255, 255, 120), 2, 5, 5)
    for sx in (-11, 11):
        p = X(sx, 8)
        d.ellipse([p[0] - 6, p[1] - 6, p[0] + 6, p[1] + 6], outline=(255, 255, 255, 255), width=3)
    label(d, X(-10.5, 6.7), "● lichte Mindesthöhe 8,0 m bei |x| = 11", f_tiny, fill=WARM + (255,), anchor="lm", stroke=2)
    arrow(d, X(0, 8.15), X(0, 9.0), (255, 224, 181, 255), 2, 8)
    label(d, X(0.6, 8.55), "Scheitel 9,1 m", f_tiny, fill=WARM + (255,), anchor="lm", stroke=2)
    arrow(d, X(-11, -1.6), X(11, -1.6), (130, 250, 255, 255), 3, 12)
    label(d, X(0, -1.6), "lichte Breite 22,0 m", f_mid, fill=(130, 250, 255, 255), anchor="mm", stroke=3)
    dashed_line(d, X(-11, 0), X(-11, -1.6), (130, 250, 255, 160), 2, 5, 5)
    dashed_line(d, X(11, 0), X(11, -1.6), (130, 250, 255, 160), 2, 5, 5)
    img.alpha_composite(ov)
    bars(img, "start_gate — Start-/Zielportal (G0)  ·  Öffnungsnachweis",
         "Orthogonale Vorderansicht (Blick entlang +Y)  ·  Außen 28,0 × 5,0 × 12,0 m  ·  Tiefe 5,0 m  ·  Öffnung 22,0 × 8,0 m",
         ["SAT-Test auf exportierten GLB-Daten: 0 Dreiecke im freien Volumen |x| ≤ 11, |y| ≤ 2,5, z ∈ [0, 8].",
          "Gemessen: Breite 22,00 m, Mindesthöhe 8,00 m am Auflager, Scheitel 9,10 m; Außen 28,0 × 5,0 × 12,0 m."])
    out = os.path.join(PV, "structures_start_gate_clearance.png")
    img.convert("RGB").save(out)
    print("wrote", out)


def make_contact_sheet():
    cards = [
        ("structures_citadel.png", "Lir-Zitadelle — Skyline", "city_tower_a/b/c + city_arch auf Rosenquarz-Plateau"),
        ("structures_rib_arch.png", "rib_arch — Knochenbogen (G1)", "Außen 54 × 10 × 32 m · Öffnung 36 × 26 m frei"),
        ("structures_dive_barrier.png", "dive_barrier — Tauchschwelle (G4)", "68 × 24 m · Felsbrücke ab z = −9 m · Stützen |x| ≥ 28 m"),
        ("structures_dive_barrier_underwater.png", "dive_barrier — Unterwasserdurchfahrt", "Blick aus z ≈ −20 m durch die 56 m breite Öffnung"),
        ("structures_jump_walls.png", "jump_wall_a / jump_wall_b — Riffkämme", "26 × 11 m · Oberkante 5,0 m (a) bzw. 5,6 m (b)"),
        ("structures_start_gate.png", "start_gate — Start-/Zielportal (G0)", "28 × 5 × 12 m · Öffnung 22 × 8 m frei"),
        ("structures_gate_pylon.png", "gate_pylon — Torboje/Pylon", "2,4 m breit · 7,0 m über Wasser · 4,1k Dreiecke"),
        ("structures_city_tower_a.png", "city_tower_a — Hauptspirale", "130 m hoch · Grundfläche 24 × 24 m · 22,2k Dreiecke"),
        ("structures_city_tower_b.png", "city_tower_b — verschlungene Doppelspirale", "95 m hoch · Grundfläche 26 × 22 m · 20,6k Dreiecke"),
        ("structures_city_tower_c.png", "city_tower_c — Lir-Cluster", "75 m hoch (Nebenspitzen 61/56 m + Pavillon) · 34 × 28 m · 32,1k Dreiecke"),
        ("structures_city_arch.png", "city_arch — Rippenarkade/Torhaus", "42 × 14 × 45 m · Öffnung 26 × 26 m frei · 17,4k Dreiecke"),
        ("structures_rib_arch_clearance.png", "rib_arch — Öffnungsnachweis", "Orthogonale Vorderansicht mit freiem 36 × 26 m-Quader"),
    ]
    cols = 4
    cw, ch = 560, 360
    gap = 20
    margin = 36
    title_h = 116
    label_h = 62
    rows = (len(cards) + cols - 1) // cols
    W = margin * 2 + cols * cw + (cols - 1) * gap
    H = title_h + rows * (ch + label_h) + (rows - 1) * gap + margin + 18
    sheet = Image.new("RGB", (W, H), (7, 17, 24))
    d = ImageDraw.Draw(sheet)
    for y in range(H):
        t = y / H
        d.line([(0, y), (W, y)], fill=(int(7 + 6 * t), int(18 + 12 * t), int(26 + 14 * t)))
    d.rectangle([0, 0, W, 78], fill=(6, 14, 20))
    d.rectangle([0, 78, W, 82], fill=CYAN)
    label(d, (margin, 20), "AETHERWAKE  ·  GEBAUTE STRUKTUREN", font(38), fill=(255, 255, 255), stroke=0)
    label(d, (W - margin, 30), "Arbeitspaket 6.3  ·  Blender 5.2 → GLB (Y-up)  ·  alle Maße in Metern, Blender +Y = Fahrrichtung", font(20, False), fill=(170, 205, 212), anchor="ra", stroke=0)
    label(d, (margin, 86), "rib_arch · dive_barrier · jump_wall_a/b · city_tower_a/b/c · city_arch · gate_pylon · start_gate  —  Originalarbeiten, alle GLBs einzeln unter assets/models/structures/", font(21, False), fill=(150, 200, 208), stroke=0)
    for i, (fn, title, sub) in enumerate(cards):
        r, c = divmod(i, cols)
        x0 = margin + c * (cw + gap)
        y0 = title_h + 14 + r * (ch + label_h + gap)
        d.rectangle([x0 - 1, y0 - 1, x0 + cw + 1, y0 + ch + 1], fill=(3, 9, 13), outline=(38, 74, 86), width=1)
        p = os.path.join(PV, fn)
        if os.path.exists(p):
            im = Image.open(p).convert("RGB")
            s = min(cw / im.width, ch / im.height)
            nw, nh = int(im.width * s), int(im.height * s)
            sheet.paste(im.resize((nw, nh), Image.LANCZOS), (x0 + (cw - nw) // 2, y0 + (ch - nh) // 2))
        else:
            label(d, (x0 + cw // 2, y0 + ch // 2), "missing " + fn, font(20), fill=RED, anchor="mm", stroke=0)
        label(d, (x0 + 2, y0 + ch + 9), title, font(23), fill=(240, 250, 252), stroke=0)
        label(d, (x0 + 2, y0 + ch + 36), sub, font(17, False), fill=(140, 200, 212), stroke=0)
    out = os.path.join(PV, "structures_contact_sheet.png")
    sheet.save(out, quality=94)
    print("wrote", out, sheet.size)


if __name__ == "__main__":
    make_clearance_rib()
    make_clearance_gate()
    make_contact_sheet()
