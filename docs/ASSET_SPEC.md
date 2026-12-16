# AETHERWAKE — Asset- und Pipeline-Spezifikation (Arbeitsstand)

Diese Datei ist die verbindliche Schnittstelle zwischen Blender-, Textur-, Audio- und Godot-Arbeit. Alle Assets sind Originalarbeiten. boat.png im Projektwurzelverzeichnis ist ausschließlich Stilreferenz und wird nicht eingebettet oder extrahiert. Keine externen Downloads.

## 1. Technische Umgebung

- Blender: /Applications/Blender.app/Contents/MacOS/Blender (5.2.2 LTS), headless mit -b -P.
- Godot: /Applications/Godot.app/Contents/MacOS/Godot (4.7.2).
- Python: /opt/anaconda3/bin/python3 mit numpy, PIL, scipy.
- Arbeitssprache für Bezeichner: Englisch; Dokumentation und UI: Deutsch.

## 2. Koordinaten und Export

- Godot: +X rechts/Osten, +Y oben, -Z vorwärts/Norden. 1 Einheit = 1 m.
- Boot, Streckenobjekte (Tore, Kämme, Tauchschwelle, Rippenbogen): In Blender zeigt die Fahrrichtung entlang +Y, die Breite entlang X, oben ist +Z. Der glTF-Export (Y-up) macht daraus in Godot -Z als Fahrrichtung. Ursprung liegt auf der Wasserlinie (y = 0) in der Mitte.
- Felsen, Inseln, Korallen: Ursprung an der Basis bzw. auf Wasserhöhe; +Z in Blender ist oben. Basen dürfen einige Meter unter die Wasserlinie reichen.
- GLB-Export: eine Datei pro Asset, Materialien eingeschlossen, apply modifiers, Y-up, keine Kameras/Lichter, keine Animationen. Objektnamen sprechend. Getrennte Kollisionsdateien enden auf _col.glb (nur low-poly Kollisionsgeometrie, gleiche Transformation).
- Materialnamen sind die Schnittstelle zu Godot. Nur die unten aufgeführten Namen verwenden; Godot ersetzt die Optik über eigene Materialien. In Blender dürfen die Materialien einfache PBR-Farben haben, die der Palette nahekommen.
- Quelldateien: Skripte unter tools/... sind die Quelle der Wahrheit; zusätzlich .blend unter assets/blender ablegen.

## 3. Kunstrichtung

Referenz boat.png: perl silbernes, langes Speedboot mit spitzer Nase, dunkler durchgehender Kanzel, cyanfarbenen Lichtnähten, Seiteneinlässen und zwei Triebwerken an einem Steg; türkises Wasser; rosenquarzfarbene, schroffe Felsnadeln; weiße organisch gerippte Kristallarchitektur mit Türkisglas; warmes Gegenlicht; zwei Monde am Himmel.

- Palette über Wasser: Perl silber #D9D8D1, dunkles Graphit #1B2228, Tiefes Tannengrün-Türkis #0C5963, Lagunentürkis #57D8CF, Rosenquarz #B86F5F bis #E0A58F, warmes Sonnenlicht #FFE0B5, Himmelblau #77C8D6, Energie-Cyan #36F2FF, sparsam Magenta/Violett #A653C8 in Korallen.
- Unter Wasser: Tiefenverlauf von Türkis zu Indigo; leuchtende Korallen in Cyan, Violett und warmem Orange; dunkle Felswände mit glühenden Adern.
- Formensprache: fließende, organische Kurven; weiße Keramikrippen mit eingesetztem Türkisglas; Felsen mit Schichtung, Graten und ausgefransten Kanten. Kein dystopisches Neon, keine rechteckigen Cyberpunk-Blöcke.
- Zielniveau: Die Assets müssen in gerenderten Godot-Screenshots aus der Egoperspektive und in der Totalen überzeugen. Große, klare Silhouetten sind wichtiger als kleine Details, aber die Hero-Assets brauchen saubere Kanten, Bevels, Materialtrennung und keine offensichtlichen Low-Poly-Fehler.

## 4. Verbindliche Materialnamen

Boot: Boat_Hull, Boat_Dark, Boat_Glass, Boat_Emit, Boat_Interior, Boat_Foil, Boat_Thruster.

Terrain: Rock_Strata (Rosenquarz-Fels), Rock_Glow (leuchtende Adern/Akzente), Seabed_Sand (Sand/Seeboden), Coral_Body, Coral_Emit, Kelp.

Strukturen: City_Ceramic (weiße Keramik), City_Glass (türkises Kristallglas), City_Emit (Lichtlinien), Gate_Metal, Gate_Energy, Rock_Strata, Rock_Glow.

Godot mappt diese Namen auf eigene Shader/Materialien. Weitere Namen nur nach Rücksprache; nicht stillschweigend einführen.

## 5. Weltlayout (Godot-Koordinaten, Meter)

Rennschleife (Mittellinie, geschlossen, ca. 1,88 km), Tore:
- G0 Start/Ziel (0, 250), Fahrtrichtung Osten; Torbreite 22 m.
- G1 Knochenbogen (175, 235), Breite 20 m; großer Rippenbogen bei s ≈ 168–180 m.
- G2 Rosenstacheln (315, 150), Breite 18 m.
- G3 Rosenstacheln (330, 0), Breite 16 m.
- G4 Tauchschwelle (270, -165), Unterwassertor bei y = -18 m, Breite 16 m, Öffnungshöhe 9 m; Felsbrücke über der Fahrrinne.
- G5 Glasrinne (100, -230), Breite 18 m; Korallenzone, Strömung.
- G6 (-95, -245), Breite 18 m; Riffkamm I bei s = 1154 m (ca. (-185,6, -217,7)), also 95 m nach G6.
- G7 Schleierkurve (-255, -165), Breite 18 m.
- G8 Sturmsporn (-320, 20), Breite 16 m; Hairpin, Sea Stack außerhalb bei etwa (-375, 80).
- G9 (-190, 220), Breite 18 m; Riffkamm II bei s = 1784 m (ca. (-98,8, 240,8)), also 95 m nach G9.
- Zwischenpunkte der Mittellinie: (85,248), (255,204), (335,75), (315,-95), (190,-212), (0,-242), (-185,-218), (-300,-80), (-285,130), (-90,242).

Orientierungspunkte:
- Zitadelle: zentrale Insel bei etwa (0, -20), Inselfläche ca. 170 × 110 m, Plateau y ≈ +10 bis +14 m; Türme bis 150 m.
- Tiefenauge: Unterwasserschacht bei (55, -275), Radius ca. 30 m, Seeboden y = -130 m. Ringe bei y = -35, -65, -96 m. Liegt nördlich der Strecke zwischen G5 und G6.
- Tauchschwelle: bei G4 (270, -165), Felsbrücke über die gesamte Fahrrinne; Durchfahrt nur unter Wasser, Tor bei y = -18 m. Seeboden darunter mindestens −34 m.
- Riffkamm I: bei s = 1154 m, 5,0 m über Wasser; Riffkamm II: bei s = 1784 m, 5,6 m über Wasser. Jeweils quer zur Fahrrichtung, in Godot lokale Breite X, Fahrrichtung -Z. Umgesetzt mit 9 Segmenten à 26 m Breite im Abstand von 25 m, je 11 m tief; Kollision als Boxen mit exakter Oberkante.

> **Integrationsstand (umgesetzt):** Maßgeblich sind die Werte in `src/race/course_layout.gd`. Die Oberflächentore haben eine
> Öffnung von y = -2,0 bis +8,0 m, damit Boote in Wellentälern zuverlässig zählen. Die Tauchschwelle liegt bei G4
> (270,-165), -18 m, mit einem Tauchgraben von r ≈ 100 m (Kern bis -40 m). Die Riffkämme wurden um 95 m hinter G6/G9
> verschoben. Details zu Assets, Architektur und Tests: `docs/IMPLEMENTATION.md` und `README.md`.

## 6. Delivarables je Arbeitspaket

### 6.1 Boot (boat-artist)

Dateien: assets/models/boat.glb, assets/models/boat_lod1.glb, assets/blender/boat.blend, Skript tools/blender/build_boat.py.

- Länge 8,6 m (Blender Y), Breite 2,7 m (X), Ursprung Wasserlinie mittig. Bug zeigt in Blender +Y. Rumpf reicht ca. 0,7 m unter die Wasserlinie.
- Silhouette laut Referenz: sehr lange, schmale, spitze Nase; niedrige, dunkle, durchgehende Kanzel; breite, muskulöse Heckflanken; zwei runde Triebwerksdüsen hinten; Seiteneinlässe; feine cyanfarbene Lichtnähte; hydrophobe Hydrofoil-Flügel; kleine Scheinwerfergehäuse am Bug.
- Getrennte bewegliche Klappen als eigene Knoten mit Drehpunkt an der Hinterkante/Hauptachse: Foil_Front_L, Foil_Front_R, Foil_Rear. Godot dreht sie später um die lokale X-Achse. Sie müssen im exportierten GLB als eigene Nodes mit sinnvollem Ursprung erhalten bleiben.
- Materialien: genau die Boot-Materialnamen aus Abschnitt 4. Cockpit angedeutet (Sitze, Konsole) hinter dunklem Glas.
- Budget: 50–70k Dreiecke für boat.glb, 15–20k für boat_lod1.glb. Saubere Normals/Shading, keine offenen Löcher, keine doppelten Flächen.
- Der Hero-Look entsteht überwiegend durch Geometrie und Materialtrennung; optionale 2K-Detailkarten für das Boot sind erlaubt (boat_panel_normal.png, boat_roughness.png in assets/textures), aber nicht Pflicht.
- Validierung: Export in Godot-nahe Vorschau rendern (Blender Cycles/EEVEE) und als PNG unter artifacts/asset_previews/boat_*.png ablegen; Geometrie und Materialien im Bericht nennen.

### 6.2 Terrain und Natur (terrain-artist)

Dateien in assets/models/terrain/: seabed.glb, seabed_col.glb, island_center.glb, island_center_col.glb, island_a.glb, island_a_col.glb, island_b.glb, island_b_col.glb, island_c.glb, island_c_col.glb, spire_a.glb, spire_b.glb, spire_c.glb, spire_d.glb, seastack_a.glb, seastack_b.glb, sunken_rib.glb, coral_fan_a.glb, coral_fan_b.glb, coral_tube_a.glb, coral_tube_b.glb, coral_rock_a.glb, coral_rock_b.glb, kelp_a.glb, kelp_b.glb. Skript tools/blender/build_terrain.py, Quelle assets/blender/terrain_kit.blend.

Seeboden (Godot-Koordinaten; Blender Y = -Godot Z):
- Rechteck X ∈ [-520, 520], Z ∈ [-470, 430], Gitter ca. 5 m. Grundtiefe y ≈ -14 m mit sanfter Dünen-/Riffmodulation (±2 m).
- Tiefenauge bei (55, -275): trichterförmiger Schacht, Rand bei r ≈ 55 m auf -14 m, Boden y = -130 m im Bereich r ≤ 28 m, terrassierte Wände; genügend Auflösung für die Schachtwände. Keine Überhänge, die die Kollision erschweren.
- Graben bei G4 (270, -165): trichterartige Vertiefung auf y ≈ -40 m im Radius 45 m, damit ein Tor bei -18 m sicher passiert werden kann.
- Flache Korallenzone bei G5 (ca. (95, -215), Radius 80 m): Seeboden auf y ≈ -6 bis -8 m anheben, weich in die Umgebung übergehen, nicht flacher als -5,5 m.
- Außerhalb dieser Zonen wieder Basisniveau. Alles unter Wasser, keine Inseln im Seeboden.
- seabed_col.glb: decimierte Kollision (Ziel < 8k Dreiecke), gleiche Oberfläche inklusive Schacht und Graben (der Schacht muss tief genug sein, damit das Boot bis -100 m tauchen kann, ohne den Boden zu berühren; Notfalls Schacht in der Kollision etwas tiefer/gröber).
- Material Seabed_Sand; optional zweites Material Rock_Strata für Felszonen im Schacht/Graben.

Inseln:
- island_center: ca. 170 × 110 m (X × Godot Z), Plateau bei y ≈ +10 bis +14 m, maximale Höhe ca. +22 m, steile Rosenquarz-Klippen, unregelmäßige Küste, flacher Sockel unter Wasser. Wird bei (0, -20) platziert.
- island_a: ca. 180 × 120 m, Plateau +8 bis +16 m, Maximalhöhe ca. +28 m.
- island_b: ca. 130 × 90 m, Plateau +6 bis +12 m, Maximalhöhe ca. +20 m.
- island_c: ca. 200 × 140 m, höher, Plateau +12 bis +25 m, Maximalhöhe ca. +42 m. Als große Randkulisse.
- Alle Inseln mit _col.glb (low-poly, < 5k Dreiecke). Materialien Rock_Strata, optional Rock_Glow für wenige Adern.

Felsen (Ursprung Wasserlinie, Basis reicht bis y ≈ -8 m):
- spire_a: 55 m hoch, Basisradius ~9 m, schlank, scharfe Grate.
- spire_b: 38 m hoch, gebogen/überhängend, Basisradius ~7 m.
- spire_c: Cluster aus 3–4 Nadeln, max. 48 m, Basisradius ~15 m.
- spire_d: Hero-Nadel, 75 m hoch, Basisradius ~12 m.
- seastack_a: 28 m hoch, breiter Pilzfelsen mit Überhang, Basisradius ~10 m.
- seastack_b: 18 m hoch, gedrungen, Basisradius ~12 m.
- Materialien Rock_Strata, sparsam Rock_Glow. Keine Kollisionsdateien nötig (Godot nutzt das visuelle Mesh).

Tiefenauge-Deko: sunken_rib.glb — gigantischer versunkener Rippenbogen, Spannweite ca. 55 m, Höhe ca. 40 m, Material Rock_Strata/Rock_Glow, Ursprung am Bogenfuß. Wird im Schacht platziert.

Flora (Ursprung Basis, +Y hoch, geringe Polygonzahl, für MultiMesh):
- coral_fan_a (1,6 m), coral_fan_b (2,4 m), coral_tube_a (1,2 m), coral_tube_b (2,2 m), coral_rock_a (1,0 m), coral_rock_b (2,2 m), kelp_a (8 m), kelp_b (14 m). Materialien Coral_Body, Coral_Emit, Kelp, Rock_Strata. 300–2500 Dreiecke je Asset.
- Kelp lang und schmal, leicht geschwungen, damit ein Vertex-Sway in Godot gut wirkt.

Budget gesamt: Seeboden < 90k Dreiecke, Inseln je 6–15k, Felsen je 2–8k, Flora multiplicativ. Vorschauen unter artifacts/asset_previews/terrain_*.png rendern.

### 6.3 Gebaute Strukturen (structures-artist)

Dateien in assets/models/structures/: rib_arch.glb, rib_arch_col.glb, dive_barrier.glb, dive_barrier_col.glb, jump_wall_a.glb, jump_wall_a_col.glb, jump_wall_b.glb, jump_wall_b_col.glb, city_tower_a.glb, city_tower_b.glb, city_tower_c.glb, city_arch.glb, gate_pylon.glb, start_gate.glb. Skript tools/blender/build_structures.py, Quelle assets/blender/structures.blend.

- rib_arch: weißer, organisch gerippter Rippenbogen (Knochenbogen), Spannweite außen ca. 54 m, lichte Öffnung mindestens 36 m breit und 26 m hoch, Tiefe entlang der Fahrrichtung ca. 10 m, Höhe über Wasser ca. 32 m. Materialien City_Ceramic, City_Glass, City_Emit. Ursprung Wasserlinie in der Mitte der Öffnung, Fahrrichtung Blender +Y. Kollision nur an den Bogenbeinen/Flanken (rib_arch_col.glb), die Öffnung muss für Boote mit 30 m Breite frei sein.
- dive_barrier (Tauchschwelle): massive Felsbrücke quer zur Fahrrinne. Breite X ca. 68 m, Tiefe entlang Fahrrichtung ca. 24 m, massive Steinmasse von y ≈ -9 m bis y ≈ +22 m (organische Bogenform, oben mit Felsen und wenigen Lichtadern). Für |X| < 28 m und y < -10 m darf keine Geometrie die Unterwasserdurchfahrt versperren. Seitliche Stützen erst bei |X| ≥ 28 m. Der Spieler muss unter der Brücke hindurchtauchen; das Tor liegt bei y = -18 m. Materialien Rock_Strata, Rock_Glow. dive_barrier_col.glb als robuste, einfache Kollision (Box/Keil, Decksfläche ca. y ≥ -9 m, Öffnung darunter frei).
- jump_wall_a / jump_wall_b (Riffkämme): jeweils 26 m breit (X), 11 m tief (Fahrrichtung), Oberkante 5,0 m (a) bzw. 5,6 m (b) über Wasser, Basis bis y ≈ -6 m. Schroffe, überhängende Gesteinsrippe mit klarer, möglichst gleichmäßiger Oberkante im mittleren Bereich, damit ein Boot bei ca. 8–10 m Scheitelhöhe sicher darüber hinwegkommt. Die Enden sollen sich zum Aneinanderreihen eignen (Kacheln mit 26 m Abstand, leichte Überlappung erlaubt). Materialien Rock_Strata, Rock_Glow. _col.glb als einfache Kollision (Box/Prisma mit exakter Oberkante und Breite).
- Lir-Zitadelle: city_tower_a (ca. 130 m hoch, Grundfläche 24 × 24 m), city_tower_b (ca. 95 m hoch, zwei schlanke, verschlungene Rippen, Grundfläche 26 × 22 m), city_tower_c (Cluster 55–75 m, Grundfläche 34 × 28 m), city_arch (Rippenarkade/Torhaus, ca. 45 m hoch, 42 m breit, 14 m tief, große Öffnung). Weiße, organisch gerippte Keramikschalen mit eingesetztem Türkisglas, Lichtlinien; keine rechteckigen Wolkenkratzer. Materialien City_Ceramic, City_Glass, City_Emit. Ursprung auf der Basis (y = 0). Budget 15–35k Dreiecke je Modul. Keine Kollision nötig (Zitadelle steht auf der Insel).
- gate_pylon: eine einzelne Torboje/Pylon für Oberflächentore; ca. 7 m über Wasser, 2,4 m breit, schlank, weiß/grau mit cyanem Leuchtstreifen; Ursprung auf Wasserlinie, +Y hoch. Wird von Godot links/rechts eines Tores aufgestellt. Material Gate_Metal, Gate_Energy, City_Ceramic. 2–5k Dreiecke.
- start_gate: Start-/Zielportal, Öffnung mindestens 22 m breit und 8 m hoch, Gesamthöhe ca. 12 m, Tiefe ca. 5 m; zwei elegante Türme plus verbindender Bogen mit Energieband. Material Gate_Metal, City_Ceramic, Gate_Energy. Ursprung Wasserlinie in der Öffnungsmitte, Fahrrichtung Blender +Y.
- Vorschauen unter artifacts/asset_previews/structures_*.png rendern.

### 6.4 Himmel und Texturen (sky-textures)

Dateien: tools/blender/build_sky.py, assets/sky/lir_sky.hdr (2048×1024 oder 4096×2048, equirectangular, Radiance HDR), assets/sky/sky_config.json, tools/textures/generate_textures.py, assets/textures/*.png.

- Himmel: goldene Stunde, tief stehende Sonne, weiche Wolkenbänder, türkiser bis cremefarbener Horizont, zwei Monde (großer blasser Mond und kleiner Begleiter) wie in der Referenz. Sonnenrichtung in Godot (vom Ursprung zur Sonne): (-0.58, 0.30, 0.42), normalisiert; in Blender-Richtung (x, -z_godot, y_godot) = (-0.58, -0.42, 0.30). Diese Richtung in sky_config.json als sun_dir_godot [x,y,z] und sun_dir_blender [x,y,z] ablegen. Keine Sterne, kein Nachtlook. Cycles-Render oder äquivalente hochwertige Erzeugung, in Blender headless. Himmel muss am Horizont nahtlos und in alle Blickrichtungen ansehnlich sein.
- sky_config.json zusätzlich: moon_large_dir_godot, moon_small_dir_godot, palette (Himmel Horizont/Zenit).
- Texturen (kachelbar, nahtlos, PNG, sRGB wo Farben, Non-Color für Normal/Roughness):
  - rock_basecolor.png (1024, rosenquarzfarbene Schichtung), rock_normal.png (1024), rock_roughness.png (1024, Graustufen).
  - sand_basecolor.png (1024, helles Korallensand-Beige mit feinen Rippeln), sand_normal.png (1024).
  - water_normal_a.png (512, blaue/neutrale Normal Map für feine Wellen), water_normal_b.png (512).
  - foam_noise.png (512, Graustufen, weiche Schaumblasen/Flecken).
  - caustics.png (512 oder 1024, Graustufen, netzartige Kaustik, kachelbar).
  - panel_normal.png (1024, feine Plattennähte für Keramikbauten, optional).
  - Optional: lens_drops.png (512 RGBA, Wassertropfen für Kameraübergang).
- Die Texturen werden in Godot über eigene Shader/Materialien verwendet. Auf Kachelbarkeit und ausreichenden Kontrast bei 2–20 m Betrachtungsabstand achten. Vorschau-XY-Kachel (2×2) unter artifacts/asset_previews/textures_*.png ablegen.

### 6.5 Audio (sound-designer)

Dateien: tools/audio/generate_audio.py, assets/audio/*.wav. 48 kHz, 16-bit PCM, Mono für SFX, Stereo für Musik/Ambiente. Keine externen Samples; alles synthetisch mit Python/numpy/scipy. Peaks unter -1 dBFS, Loops nahtlos (Ende = Anfang ohne Klick), keine Stille-Fehler.

Musik (Schleifen): music_title.wav (60–80 s, ruhig, ätherisch, warme Flächen, sanfte Arpeggien), music_race.wav (80–110 s, treibend, ca. 112–124 BPM, Synth-Bass, Arpeggios, Percussion, aber nicht hektisch), stinger_result.wav (3–5 s, auflösender Akkord).
Ambiente (Schleifen, Stereo): amb_sea.wav (30–45 s, Meeresrauschen, Wind, sehr seltene fremdartige Rufe), amb_deep.wav (30–45 s, Unterwasserdrone, tiefe Röhren, ferne Klicks).
Fahrschleifen (Mono, 2–6 s nahtlos): engine_idle.wav, engine_cruise.wav, engine_boost.wav, water_rush.wav, dive_bubbles.wav.
Einmal-Sounds (Mono): sfx_gate_1.wav, sfx_gate_2.wav, sfx_gate_3.wav, sfx_lap.wav, sfx_finish.wav, sfx_countdown.wav, sfx_go.wav, sfx_boost_start.wav, sfx_boost_end.wav, sfx_drift.wav, sfx_collision.wav, sfx_splash_small.wav, sfx_splash_big.wav, sfx_breach.wav, sfx_land_clean.wav, sfx_land_hard.wav, sfx_dive_in.wav, sfx_ring.wav, sfx_depth_warn.wav, sfx_rescue.wav, sfx_record.wav, sfx_ui_hover.wav, sfx_ui_click.wav, sfx_ui_back.wav.
- Klangbild: hochwertige Synthese mit Hüllkurven, Filterbewegung, Hall, Layering; keine schrillen Rechtecke. UI-Sounds dezent. Engine: sattes Summen/Winseln, Boost mit Druck. Tor-Chimes als aufsteigende Motive (1→2→3). 
- Report mit Dauer, Peak, RMS und Loop-Check; ggf. kleine Vorschau nicht nötig. Godot setzt Loop-Flags zur Laufzeit.

## 7. Zusammenarbeit

- Jedes Arbeitspaket schreibt nur in seine Dateien/Ordner. Godot-Quellcode, Szenen, project.godot und diese Spezifikation werden von den Asset-Agenten nicht verändert.
- Ergebnisse und Abweichungen im Abschlussbericht nennen, inklusive Dateiliste, Dreieckszahlen, gefundener Probleme und Nutzungshinweise.
- Bei Konflikten oder unklaren Anforderungen: konservative, im Zweifel einfachere Lösung wählen, die die Spezifikation einhält, und im Bericht vermerken.
- Zwischenstände dürfen jederzeit als fertige Dateien gespeichert werden; die Godot-Integration liest die Dateien bei Fertigstellung.
