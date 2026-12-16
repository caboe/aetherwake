# AETHERWAKE – Arbeitspaket 6.1: Hero-Boot „NACRE-7" (boat-artist)

Stand: 2026-12-16 · Blender 5.2.2 LTS (headless, Cycles GPU/Metal) · Godot 4.7.2 Import verifiziert

## 1. Dateien

| Datei | Größe | Inhalt |
|---|---|---|
| `assets/models/boat.glb` | 1,19 MB | Hero-Boot, 24 Nodes, 53.000 Dreiecke, 7 Materialien, Y-up, 0 Kameras/Lichter/Animationen |
| `assets/models/boat_lod1.glb` | 461 KB | LOD1, identische 24 Node-Namen/Pivots, 16.686 Dreiecke |
| `assets/blender/boat.blend` | 857 KB | Quelle: Collection `NACRE7_Hero` (sichtbar, 24 Objekte) + `NACRE7_LOD1` (versteckt, Präfix `LOD1_`), sauber ohne Preview-Objekte |
| `tools/blender/build_boat.py` | 118 KB | reproduzierbares Generator-Skript: Modell, LOD1, Validierung, GLB-Export, .blend, 8 Preview-Renderings inkl. Bloom-Post |
| `artifacts/asset_previews/boat_*.png` | 8 × 1600×900 | Vorschau-Renderings (Cycles, 96 Samples, OIDN, Bloom/Vignette-Post) |
| `artifacts/asset_previews/boat_validation.json` | 46 KB | maschinenlesbarer Validierungsbericht (pro Objekt + Summen + Foil-Pivots) |
| `artifacts/asset_previews/boat_report.md` | – | dieser Bericht |

Reproduktion (vollständig, ~8 min inkl. Renderings):

```
/Applications/Blender.app/Contents/MacOS/Blender -b --factory-startup -P tools/blender/build_boat.py
# nur bauen/exportieren/speichern (0,9 s):
/Applications/Blender.app/Contents/MacOS/Blender -b --factory-startup -P tools/blender/build_boat.py -- --no-render --previews none
```

Hinweis: Ein erneuter Lauf überschreibt `boat.blend` und legt dabei von Blender automatisch `boat.blend1` als Backup an (kann gelöscht werden).

## 2. Design / Look

Langer, schmaler, spitzer Pearl-Silber-Rumpf (8,60 m × 2,70 m, Tiefgang 0,70 m) mit:
- **Cove/Groove entlang der Wasserlinie** (dunkles Graphit, konkav in den Rumpf modelliert) mit **durchgehender Cyan-Lichtnaht** vom Bug bis Mittschiff, die sich um den Bug zieht; darunter dunkler Unterwasserrumpf, dessen dunkle Flanke nach achtern diagonal ausläuft.
- **Dunkle Teal-Glasblase** (durchgehende Kanzel, 3,45 m lang) mit Graphit-Sockelrahmen, zwei Dachbügeln, Mittellängsspinne; darunter **Cockpit mit 2+2-Schalensitzen** (Pearl-Schalen, dunkle Polster, Cyan-Akzente), **Konsole mit Bordinstrumenten, Displays, Butterfly-Steuerrad, Gashebel, Mittelkonsole** – durch das getönte Glas sichtbar.
- **Seiteneinlässe** (konform in die Flanke modelliert: Silberlippe, dunkler Kanal, 3 Titan-Lamellen, Cyan-Lichtkante) und **runde Energie-/Docking-Ports** (Titan-Bezel, Cyan-Leuchtring, dunkle Iris, 6 radiale Tabs) an der achteren Schulter.
- **Zwei runde Hydrojet-Triebwerke** (dunkle, in das Spiegelheck auslaufende Nacelle, Titan-Düsenlippe, konvergenter Innenkanal mit Cyan-Leuchtring, Spinner, 9 verwundene Stator-Schaufeln) – 0,55 m Durchmesser, achtern bündig zur 8,60-m-Hüllkurve.
- **Heckkomposition**: skulptierte Motorabdeckung mit 3 Lüftungsschlitzen je Seite und Cyan-Spinalleuchte, zwei geschwungene **Dorsalfinnen** (dunkle Vorderkante, leuchtende Hinterkante), **Aero-Blade** (Ducktail-Flügel mit hochgezogenen Spitzen, leuchtender Hinterkante, 2 Pylonen), Spiegelheck mit silberner Oberfläche, dunkler Mittelspine mit Lichtbalken und Chevron-Emblem.
- **Aktive Hydrofoils**: vorderes Canard-Paar `Foil_Front_L/R` (gepfeilt, 29° Anhedral, 0,72 m Spannweite je Seite, aufgebogene Tiplets, leuchtende Hinterkante) und `Foil_Rear` (Zentralstiel + gepfeilter Elevator, Spannweite 2,04 m, Winglets, leuchtende Hinterkante), jeweils mit festen Scharnier-Fairings am Rumpf (`Foil_Mounts`).
- **Bug**: 2 integrierte Scheinwerfer-Pods auf dem Vordeck (dunkles Gehäuse, Silberkragen, Cyan-Linse, dunkles „Augenlid"), Vordeck-Mittelgrat, zwei geschwungene dunkle Ziernähte, flächenbündige Luke mit dunkler Fuge, kleine Cyan-Marker an Flanke und Bug.
- **Materialien** (exakt die 7 Boot-Namen, keine weiteren): `Boat_Hull` (#D9D8D1, Metall 0,86, Rauheit 0,24, Clearcoat), `Boat_Dark` (#1B2228), `Boat_Glass` (#123640, Transmission 0,95, Rauheit 0,038, Clearcoat), `Boat_Emit` (#36F2FF, Emission 8,0), `Boat_Interior` (#262B2D), `Boat_Foil` (#16252B), `Boat_Thruster` (#3B444A, Metall 1,0, Rauheit 0,20). Look entsteht aus Geometrie + Materialtrennung; optionale 2K-Detailkarten wurden bewusst nicht erzeugt (siehe Abweichungen).

## 3. Knoten & Dreiecke

24 Objekte, alle als direkte Kinder der importierten Wurzel (`boat` bzw. `boat_lod1`), keine Hierarchie-Verschachtelung, alle ohne Rotation/Skalierung; nur die drei Foils haben eine Translation (Pivot).

| Node | Hero Tris | LOD1 Tris | Materialien |
|---|---:|---:|---|
| Hull | 11.520 | 3.496 | Hull, Dark, Interior |
| Canopy_Glass | 1.904 | 576 | Glass |
| Canopy_Frame | 2.608 | 1.088 | Dark |
| Cockpit_Seats | 6.188 | 1.968 | Hull, Dark, Emit, Interior |
| Cockpit_Console | 3.276 | 864 | Hull, Dark, Emit, Interior |
| Thruster_L / Thruster_R | 2.736 / 2.736 | 1.072 / 1.072 | Dark, Emit, Thruster |
| Transom_Trim | 1.428 | 428 | Hull, Dark, Emit |
| Engine_Cover | 1.640 | 500 | Hull, Dark, Emit |
| Rear_Fin_L / Rear_Fin_R | 392 / 392 | 224 / 224 | Hull, Dark, Emit |
| Aero_Blade | 924 | 380 | Hull, Dark, Emit, Foil |
| Side_Intake_L / Side_Intake_R | 1.400 / 1.400 | 560 / 560 | Hull, Dark, Emit, Foil |
| Energy_Port_L / Energy_Port_R | 1.424 / 1.424 | 416 / 416 | Dark, Emit, Thruster |
| Flank_Blade | 1.840 | 640 | Hull |
| Foredeck_Trim | 2.160 | 500 | Hull, Dark |
| Floodlight_Pods | 1.360 | 384 | Hull, Dark, Emit |
| Light_Seam | 2.944 | 432 | Emit |
| Foil_Mounts | 1.384 | 312 | Dark, Emit |
| Foil_Front_L | 448 | 140 | Foil, Emit |
| Foil_Front_R | 448 | 140 | Foil, Emit |
| Foil_Rear | 1.024 | 294 | Foil, Emit |
| **Summe** | **53.000** | **16.686** | 7 Materialien |

Budget: Hero 50–70k → 53.000 ✓ · LOD1 15–20k → 16.686 ✓ (beide 24 Nodes, gleiche Namen und Pivots).
Materialanteile Hero: Hull 13.748 · Dark 17.636 · Emit 7.464 · Interior 4.040 · Glass 1.904 · Thruster 5.160 · Foil 3.048.

## 4. Foil-Nodes (Integration in Godot)

Alle drei sind eigene `MeshInstance3D`-Knoten, direkte Kinder der importierten Szene, im Ruhezustand ohne Rotation/Skalierung; lokale Achsen = Weltachsen. Pivot = Hauptachse am Rumpf (vorderes Paar: Wurzel-Holm; hinten: Scharnier am Rumpfboden). Drehung um **lokale X-Achse** (positiv = Hinterkante nach unten), empfohlen ±12–15° (bei ±15° kollisionsfrei zu Rumpf/Fairing).

| Node | Pivot Blender (x,y,z) | Pivot Godot (x,y,z) | Beschreibung |
|---|---|---|---|
| Foil_Front_L | (−0,62; 1,10; −0,475) | (−0,62; −0,475; −1,10) | Backbord-Canard, Spannweite 0,72 m nach außen, 29° Anhedral, Tiplet |
| Foil_Front_R | (+0,62; 1,10; −0,475) | (+0,62; −0,475; −1,10) | Steuerbord-Canard (Spiegelung) |
| Foil_Rear | (0,00; −3,80; −0,480) | (0,00; −0,480; +3,80) | Zentraler Elevator: Schwenkstiel + Flügel (2,04 m) + Winglets |

Feste Gegenstücke (Scharnier-Fairings, mit Cyan-Akzent) liegen in `Foil_Mounts` und decken die Wurzeln bei Drehung ab.

## 5. Validierung

**Geometrie (Skript, `boat_validation.json`, Issues = []):**
- Hero: 24 Objekte, 53.000 Tris, 26.820 Verts, 163 geschlossene Shells; **0** Non-Manifold-Kanten, **0** Boundary-/Wire-Kanten, **0** Nullflächen, **0** doppelte Flächen, **0** lose Vertices, **0** invertierte oder nahezu volumenlose Shells (alle Shells positiv orientiert, nach außen zeigende Normale).
- LOD1: 24 Objekte, 16.686 Tris, 8.591 Verts, 126 Shells; ebenfalls alle Checks 0 Fehler.
- Hüllkurve Hero: X ±1,347 · Y −4,298…+4,300 · Z −0,960…+1,165 → **2,694 × 8,598 × 2,125 m** (Länge 8,60 m, Breite 2,70 m inkl. Energie-Ports/Flankenkante; Rumpf max. 2,62 m; Rumpfboden −0,70 m, Foils bis −0,96 m). LOD1: 2,685 × 8,598 × 2,124 m.
- Bilanzierung/X: Foils bleiben innerhalb ±1,25 m; Gesamtbreite kommt von den Energie-Ports (±1,347).

**GLB (unabhängiger Parser, `check_glb.py`):**
- boat.glb: 24 Nodes / 24 Root-Nodes, exakt die erwarteten Namen, keine Extras; 24 Meshes, 63 Primitives, 53.000 Tris; 7 Materialien mit exakten Namen; 0 Kameras, 0 Lichter, 0 Animationen, 0 Skins; AABB glTF Y-up: min (−1,347; −0,960; −4,300), max (1,347; 1,165; 4,298) → Bug bei **−Z** (Godot vorwärts), Heck +Z.
- boat_lod1.glb: analog, 24 Nodes, 60 Primitives, 16.686 Tris.
- Foil-Nodes im GLB: `translation` = (−0,62; −0,475; −1,10) / (+0,62; −0,475; −1,10) / (0; −0,48; +3,80), keine `rotation`/`scale`, keine Kinder.
- Extensions: `KHR_materials_clearcoat`, `KHR_materials_transmission`, `KHR_materials_emissive_strength`, `KHR_materials_ior`.

**Godot 4.7.2 Headless-Import (GLTFDocument, `check.gd`):**
- `res://boat.glb` → Root `boat` (Node3D), 24 Kinder; 24 MeshInstance3D, 53.000 Tris; AABB pos (−1,347; −0,960; −4,300), size (2,694; 2,125; 8,598). `Foil_Front_L/R`, `Foil_Rear` als direkte Kinder (`get_node("Foil_Rear")` funktioniert), Positionen wie oben, `rotate_x(10°)` dreht um lokale X bei unveränderter Position.
- Materialien als StandardMaterial3D mit korrekten Namen/Farben/Metall/Rauheit; `Boat_Emit` mit Emission (Energie 8,0); `Boat_Glass` kommt mit `transparency = DISABLED` an (Godot ignoriert `KHR_materials_transmission`), d. h. ohne Material-Override erscheint die Kanzel in Godot dunkel-opak; mit eigenem Glas-Shader transparent. `cull_mode = Disabled` (doubleSided), Normale zeigt nach außen.
- `res://boat_lod1.glb` → Root `boat_lod1`, 24 Kinder, 16.686 Tris, Foil-Pivots identisch.

**Renderings (Cycles, GPU Metal, 96 Samples, OIDN, 1600×900, Bloom/Vignette in Post):**
| Datei | Inhalt |
|---|---|
| `boat_hero_front.png` | Hero-3/4-Front, Golden-Hour-Meer, Cyan-Naht, Kanzel, Intake, Port, Pods |
| `boat_hero_rear.png` | Hero-3/4-Heck, Triebwerke, Finnen, Aero-Blade, Energie-Port |
| `boat_side.png` | Seitenprofil mit Wasserlinie, Silhouette, Foils, Finnen |
| `boat_top.png` | Draufsicht: Planform, Cockpit unter Glas, Motorabdeckung, Finnen, Blade |
| `boat_transom.png` | Heck-Nahaufnahme: Twin-Nozzles, Mittelspine, Lichtbalken, Emblem, Blade |
| `boat_foils.png` | Studio-/Trockendock-Ansicht flach von Backbord: Front- und Heck-Hydrofoils, Unterwasserrumpf |
| `boat_detail.png` | Kanzel-/Cockpit-Nahaufnahme: Sitze, Kopfstützen, Konsole, Lichtakzente hinter Glas |
| `boat_lod1.png` | LOD1 aus Hero-Front-Kamera (visuell nahezu identisch) |

Renderzeiten: Hero-Front 87 s, Hero-Rear 83 s, Side 51 s, Top 48 s, Transom 53 s, Foils 60 s, Detail 38 s, LOD1 35 s (Summe 456 s; inkl. Export/Save 0,9 s).

## 6. Abweichungen / Hinweise

- **Optionale 2K-Karten** (`boat_panel_normal.png`, `boat_roughness.png`) wurden nicht erstellt; der Look ist rein geometrisch + materialgetrennt (laut Spezifikation optional). Keine UVs exportiert (`export_texcoords=False`), da keine Texturen verwendet werden; Godot kann bei Bedarf triplanar/texturbasiert arbeiten.
- **Breite 2,70 m** wird über die außenliegenden Energie-Ports/Flankenkante erreicht; der Rumpf selbst misst 2,62 m, die Foils bleiben innerhalb ±1,25 m. Länge 8,60 m wird von Bugspitze (+4,30) bis Triebwerksdüsen (−4,30) exakt eingehalten.
- **Glas**: in Blender/Cycles mit Transmission (dunkles Teal, Interior sichtbar) umgesetzt; GLB enthält `KHR_materials_transmission`. Godot 4.7.2 importiert das als opakes dunkles Teal – für den gewünschten Look Material `Boat_Glass` per Namen überschreiben (oder Transparenz im Godot-Material setzen). Cockpit ist vollständig modelliert und auch bei Transparenz sichtbar.
- **Triebwerke** sitzen bei z ≈ 0,24 m (Oberkante 0,50 m, Unterkante −0,02 m), Düsenmund bei y = −4,30; sie sind als eigenständige runde Nacellen mit Metalllippe, Innenkanal, Spinner und Statorschaufeln umgesetzt.
- **Foil-Pivot vorne** liegt an der Wurzel-Hauptachse (x = ±0,62), nicht am Flügelende; dadurch bleibt die Wurzel bei Drehung im Fairing. Hinten ist der gesamte Stiel+Flügel drehbar um das Rumpfscharnier.
- **LOD1** wird prozedural mit reduzierten Segmentzahlen gebaut (nicht dezimiert), gleiche 24 Node-Namen und Pivots, gleiche Materialnamen, gleiches AABB; kleine Details (Luke-Fuge, Tabs, Marker-Dashes, Hupen-Ring etc.) entfallen.
- Beim Speichern legt Blender ggf. `assets/blender/boat.blend1` an; die Datei wurde entfernt. `assets/blender/.gdignore` stammt von anderer Stelle und blieb unberührt.
- Keine Godot-Projektdateien, Szenen, `project.godot` oder `docs/ASSET_SPEC.md` verändert.
