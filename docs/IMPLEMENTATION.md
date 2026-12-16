# AETHERWAKE – Implementierungsdokumentation

Diese Notiz beschreibt Aufbau, Datenfluss, Integrationsentscheidungen und Prüfpunkte des vertikalen 1.0-Schnitts. Für Schnellstart und Spielerhinweise siehe [README](../README.md).

## 1. Architektur

```
scenes/main.tscn → src/core/game_director.gd (Node, class_name GameDirector)
  ├─ World (src/world/world.gd)
  │    ├─ WorldBuilder (Terrain, Architektur, Tore, Ringe, Strömungen, Kollisionen)
  │    ├─ Wasser + PlanarReflection (SubViewport, Layer 1/2/3)
  │    ├─ Environment + HDR-Sky + Sonne + Unterwasser-Blending + Overlay
  │    └─ Boat (RigidBody3D) + BoatVisual + CameraRig (Camera3D + Füllicht) + BoatFX
  ├─ RaceDirector (Kurs-/Rennregeln, Ringe, Respawn, Timer)
  ├─ AutopilotInput / PlayerInput / DemoInput → BoatInputState
  ├─ UIRoot (CanvasLayer: Titel, HUD, Pause, Einstellungen, Ergebnisse, Fade)
  ├─ FadeLayer
  └─ Autoloads: Settings, AudioDirector
```

**Godot 4.7.2**, Forward+; 1920×1080 Basislayout, Canvas-Stretch `canvas_items`/`expand`; alle Skripte in GDScript. Die Autoloads werden in `project.godot` gesetzt: `Settings` (Einstellungen + InputMap) und `AudioDirector` (Busse, Musik, SFX, Engine, Unterwasser-Lowpass).

### GameDirector-Zustände

`TITLE → INTRO → COUNTDOWN → RACING → RESULTS` sowie `PAUSED` und `FREEROAM`. Übergänge sind asynchron (Fade, Countdown) und werden über `_transition_token`, `_transitioning` und `_finish_serial` gegen Doppelauslösung geschützt. Pause friert den Szenenbaum ein; UI und GameDirector liegen auf `PROCESS_MODE_ALWAYS`. Nach Ergebnis, Respawn und Moduswechsel wird der Autopilot-Zustand über `_reset_autopilot_course()` zurückgesetzt. Treffer auf das letzte Tor, Flow und Tiefenringes werden über Signale an HUD/Audio/SaveData weitergegeben.

### Bootsphysik (src/boat/boat.gd)

- `RigidBody3D` mit eigenem Integrator (`_integrate_forces`), festem Medium `SURFACE`, `SUBMERGED`, `AIR`.
- **Oberfläche:** Dämppungsfeder folgt der CPU-Wellenhöhe (`WaveField`), Trimm/Pitch aus Beschleunigung; Gieren aus Lenkung mit Geschwindigkeitsabhängigkeit; bei `SURFACE` mit Q und Mindestfahrt wird der Tauchübergang ausgelöst. E an der Oberfläche gibt einen kurzen Hop; in der Luft wirkt E/Q als Nase. Bei Landung: Clean/Hard-Erkennung, Splash, Flow-Reset nur bei Respawn.
- **Unterwasser:** Tiefenhalten bei neutralem Höhenruder, Q/E beschleunigt vertikal (28 m/s²), Maximalsink/-steiggeschwindigkeit 11/13,5 m/s. Breach ab 18 m Tiefe + E; Austritt mit positiver Vertikalgeschwindigkeit. Tiefenlimit 100 m: ab 92 m weiche Verlangsamung mit Mindestsinkrate beim aktiven Tauchen, harter Clamp bei 100 m; bei losgelassenem Q bleibt die Tiefe gehalten.
- **Luft:** keine Schubkraft aus dem Wasserjet (Boost inert), Erdanziehung + aerodynamischer Widerstand, Wasserlandung ab y≈0. Kollisionen gegen statische Collider; Breach-Sprünge werden durch Vertikalgeschwindigkeit getragen.
- **Flow:** Start 20, max 100; Quellen: Tore (+), Drift (+), Strömungen, Tiefenringe. Boost ab 15 Flow für 30 Flow/s, Zielgeschwindigkeit 52 m/s; danach Abkühlen. `BoatTuning` kapselt alle Kennwerte (34 m/s Cruise, 52 m/s Boost, 100 m Tiefenlimit, u. a.).
- **Kollision:** Character-/Box-Collider der Bootshülle; `RigidBody3D.contact_monitor`-indirekt via Signale; Kollisionen setzen Flow anteilig zurück und dämpfen Geschwindigkeit; ein Stuck-/Off-Course-Schutz im RaceDirector setzt das Boot automatisch hinter das letzte Tor zurück.

### Rennlogik (src/race/race_director.gd + course_layout.gd)

- Kurs: geschlossene Catmull-Rom-Mittellinie, 1883,27 m, 10 Tore. `GateSpec` enthält Position, Forward, Right, Breite, Unterwasserkennzeichen, Öffnungshöhe. Oberflächentore: **y ∈ [−2, 8] m** (Bottom −2.0, Höhe 10.0, Zentrum 3.0); Unterwassertor G4: y ∈ [−22.5, −13.5] m.
- Tordurchfahrt wird als Segment-Schnitt in der Boots-Frame-zu-Frame-Bewegung geprüft (Ebene senkrecht zum Forward, laterale Breite, Höhenband). Die untere Oberflächenöffnung berücksichtigt Wellentäler und verhindert verpasste Torzählungen (Integrationsbug: Bootsursprung lag bei y≈−0.3 m, zuvor Bottom 0.0). Nach dem letzten Tor (Index 9) wird `next_gate_index = (gate.index + 1) % gates.size()` → 0; zuvor Index 10 verursachte Out-of-bounds und verhinderte Rundenzählung.
- 3 Runden; Zeiterfassung in `elapsed_ms_f`, Runden- und Bestzeiten; Medaillen aus `MEDAL_GOLD_MS`/`MEDAL_SILVER_MS` (2:45 / 3:10). Rennstart mit 2 s Countdown (quick-start überspringt ihn).
- Riffkämme: zwei Hindernisse (`ObstacleSpec`), 9 Boxkollisionen à 26 m Breite, 11 m Tiefe, 25 m Abstand, Oberkante 5,0/5,6 m; Positionen s = 1154,0 (nach G6) und s = 1784,0 (nach G9). Die Trigger liegen nicht in der Fahrspur, nur die Kollisionen.
- Strömungen: drei Bänder (`TideCurrentSpec`) entlang der Mittellinie unterhalb des Wassers, wirken auf Flow/Targetspeed; Shaderbänder visualisieren sie.
- Tiefenringe: drei Ringe über dem Tiefenauge bei y = −35, −65, −96 m, Radius 5,5 m; Sammeln optional in Rennen und Frei; Ringe leuchten gold bei Annäherung, gesammelte Ringe erlöschen; `world.set_ring_collected()`.
- Respawn (R oder Off-Course) setzt das Boot 6 m hinter das letzte Tor, Flow auf Startwert, 0,75 s Gate-Cooldown; verhindert sofortiges Doppelzählen.
- Freie Fahrt: `begin_free_ride()`, kein Timer/Runden/Finish, Tore geben Flow, Ringe und Rekorde zählen.
- **Auto-Respawn** greift außerhalb des Fahrkorridors (Abstand zur Mittellinie > CORRIDOR_WIDTH): nach 2 s Warnung und 4 s Off-Course-Zeit; `_update_missed_gate_hint` meldet ein verpasstes Tor (Hinweis „Tor verpasst – zurück zum letzten Tor“).

### Welt & Rendering (src/world, src/water, src/boat, src/fx)

- **WorldBuilder** lädt alle GLBs aus `assets/models/{terrain,structures}` und `boat.glb`; bei fehlendem Asset gibt es sichere Prozedural-Fallbacks. Kollisionen stammen aus `*_col.glb` (Trimesh/Concave) bzw. aus Boxen (Riffkämme, Torpfeiler) und liegen in `builder.collision_root`.
- **MaterialBinder** mappt die kanonischen Namen (Boat_Hull, Boat_Dark, Boat_Glass, Boat_Emit, Boat_Interior, Boat_Foil, Boat_Thruster, Rock_Strata, Rock_Glow, Seabed_Sand, City_Ceramic, City_Glass, City_Emit, Gate_Metal, Gate_Energy, Coral_Body, Coral_Emit, Kelp, …) auf eigene Shader. Kein Magenta-Fallback: Unbekannte Namen werden protokolliert und mit einem sicheren Material bedient (`unmapped_names` muss leer sein; Test prüft dies).
- **Texturen:** 11 Sätze (Rock base/normal/roughness, Sand, Water normal A/B, Foam, Caustics, Panel, Lens) mit Mipmaps; `MaterialBinder` prüft `missing_textures`. Material-Tints wurden auf Rosenquarz/Mauve abgestimmt (Rock-Kontrast 0.96, Triplanar 0.105) und der Flut rockt nicht mehr orange.
- **Wasser:** Plane mit Forward+-Transparenz; Shader sampelt Szene via Tiefenpass (gefärbt nach Wassertiefe), Foam, Kaustik, Planarspiegelung. PlanarReflection ist ein SubViewport mit Spiegelkamera (Layer 1 Haupt, 2 Spiegelungsproxy, 3 beide). Die Spiegelung ist UV-korrekt (Reflexe der Nadeln erscheinen aufrecht gespiegelt); Reflexionen werden als kontrollierte Emission eingeblendet. Die rohe gerichtete Licht-Specular wurde abgeschaltet (SPECULAR = 0), um einen ausgebrannten Sonnen-Glanz zu vermeiden; Glanz entsteht aus der Planarreflexion.
- **Sky & Licht:** `assets/sky/lir_sky.hdr` in Godot-Panorama-Layout (4096×2048), `sky_config.json` mit Sonne `[-0.58, 0.30, 0.42]` und Monden im NW. Für Echtzeit wurde die HDR mit `tools/textures/compress_sky_for_godot.py` komprimiert (Peak 104 → 5.99, Erhalt der Farbtonlage), Original unter `assets/blender/lir_sky_source.hdr`. ACES-Tonemapping, Belichtung 0.88, Hintergrund-Energie 0.72, Glow 0.55 / Schwelle 2.1 / HDR-Scale 0.6 / Bloom 0.015, Kontrast 1.06, Sättigung 1.10. Das Sonnenlicht (DirectionalLight) hat 1.8 Energie, warm; Ambient 0.48.
- **Unterwasser:** `World._process` mischt Environment anhand der Kamerahöhe (`depth_below`): Nebelfarbe/-dichte, Ambient, Sonnenenergie, Sky-Affect, overlay; `CameraRig` hat ein Unterwasser-Fülllicht (OmniLight am Kameraobjekt) und die Bootsscheinwerfer werden stärker (14 Energie, 70 m). Stand 1.0: Nebeldichte 0.006 am Shallow → 0.021 bei 100 m; Ambient-Farbe helles Türkis → tiefes Blau; Tiefe bleibt lesbar, Ringe, Rippe und Leuchtflora werden sichtbar. Die Overlay-Dunkelheit wurde reduziert.
- **Kamera:** Follow- und Attract-Modi; Follow-Distanz 9,8 m Höhe 3,45 m (Unterwasser 10,2 / 3,0, Luft 12,6+ / 4,8), geschwindigkeitsabhängiger FOV 62→; Attract-Titelkamera: seitlich hinter dem Boot, Blick NNW, Boot links unten, Zitadelle rechts, beide Monde oben links. Snap-Übergänge und `_has_snap`.
- **Physikinterpolation & Kamera:** Projektweit `physics/common/physics_interpolation=true`. Physik bleibt bei 60 TPS; das Rendern kann mit 60/100/120/144 Hz laufen. `CameraRig`, `BoatFX` und die Minimap lesen `Boat.get_global_transform_interpolated()` (Position und horizontale Blickrichtung), damit sie dem Boot an der Stelle folgen, an der es tatsächlich gezeichnet wird. Die Kamera selbst ist `PHYSICS_INTERPOLATION_MODE_OFF` (wird jeden Frame manuell gesetzt). Ebenfalls OFF: die in `_process` verschobene Wasseroberfläche (4-m-Snap), die Spiegelkamera, Partikel-Emitter sowie die im `_process` animierten Foils. Nach einem Respawn/Placement ruft `Boat._apply_placement` `reset_physics_interpolation()` (deferred) auf, damit nicht über die Strecke interpoliert wird. Nur Physik-/Gameplay-Code (`RaceDirector`, `AutopilotInput`, Telemetrie) nutzt weiter die rohen Tick-Werte.
- **FX:** Kielwasser-Ribbon, Splash-Pool, Gischt, Unterwasserblasen, Engine-/Boost-Partikel in `BoatFX`; Wake-Shader. Capture-Runner deaktiviert FX für statische Motive; im laufenden Spiel/Benchmark aktiv.
- **Audio:** 34 WAVs (48 kHz/16 Bit) in `assets/audio`, `AudioDirector` hält Busse (Music/SFX/Engine/Ambience), spielt Crossfades für Titel/Rennen, Engine-Loops (Idle/Cruise/Boost), Wasser-Rush/Bubbles, Unterwasser-Lowpass, gepoolte SFX. `settings` regelt Lautstärken; Audio-Validierung in `artifacts/reports/audio_report.json`; genaue Pegel siehe Bericht. Ein Ohr-/Hardware-Test steht aus.

### UI

- Eigenständiges Theme (`ui_kit.gd`): dunkles Glas, Cyan-Akzent, Gold für Hinweise/Rekorde, Godot-Systemschrift mit FontVariation (Letter-Spacing, Embolden).
- Titel: Wortmarke, Claim, Menü (Zeitfahren/Freie Fahrt/Einstellungen/Beenden), Rekordkarte (Bestzeit, Medaille, Tiefenrekord), Steuerungszeile. Tastatur- und Mausnavigation.
- HUD: Runde/Timer/beste Runde/nächstes Tor (Top-left), Minimap (Top-right, Kurs, Tore, Spieler, Ringe), Tiefenmesser mit Skale 0…−100, Geschwindigkeit km/h, Flow-Balken mit 15-Marke, Höhenruder-/Lageanzeige (künstlicher Horizont), kontextuelle Hinweise, Toasts, Countdown, Letterbox bei Intro/Finish. Hinweispanel mit Hintergrund für Lesbarkeit; Tor-Hinweis „Q: ABTAUCHEN“ nur an der Oberfläche.
- Pause: Fortsetzen, Neustart, Einstellungen, Steuerung anzeigen, Zurück zum Titel. Einstellungen: Lautstärke, Qualität, Vollbild, Kamerawackeln, Empfindlichkeit, Q/E invertieren, Standardwerte, Zurück. Ergebnisse: Zeit, Runden, Medaille, Rekord-Badges, Tiefenpunkt, neue Rekorde, Aktionen (Nochmal/Freie Fahrt/Titel).
- Qualitätsprofile (`Quality`): Low/Medium/High steuern Render-Scale, MSAA, SSAO, Glow, Reflection-Scale, Partikel, Schatten etc. Default High.

## 2. Integrationsentscheidungen & behobene Fehler

- **Tor-Höhenband:** ursprünglich Bottom 0 → Boot wurde in Wellentälern übersehen; jetzt −2 m bei Oberflächentoren. Dadurch zählen alle Tore zuverlässig; Tests prüfen die Öffnungen.
- **Next-Gate-Wrap:** nach G9 → 0 statt 10; zuvor Out-of-bounds in `_update_missed_gate_hint` und keine Runden-/Finish-Erkennung. Test deckt 3 Runden ab.
- **Riffkämme:** um 95 m nach G6/G9 verschoben; Autopilot startet Tauchbreach bei 94 m vor dem Kamm (direkt nach dem Tor), Tiefe 4,2 m, E-Pull; Sprung erreicht 8,8–10,5 m Scheitelhöhe. Nach verpasstem Sprung wird der Recovery-Zustand bei der Landung sicher beendet (kein Hängenbleiben).
- **Tauchgraben:** ursprünglich Radius 45 m; Boot kollidierte vor G4 mit dem −14 m-Boden. Terrain-Fix: r ≈ 100 m, Kern r≤55 m bis −40 m, Terrassen; Tauchkorridor G3→G4→G5 als Becken. Autopilot startet den Tauchgang bei s = G4 − 64 m und erreicht 18,6 m Tiefe vor dem Tor.
- **Tiefenlimit:** weiche Zone bremst, erlaubt aber mit gehaltenem Q eine Mindestsinkrate, sodass 100 m erreicht werden; mit neutralem Höhenruder bleibt die Tiefe erhalten. Tests: Maximaltiefe 99,4–100,4 m, Rückkehr nach oben.
- **Sonne/Bloom:** HDR Kompression + Glow-Reduktion + Wasser-Specular aus; der Sprung bei tief stehender Sonne bleibt stimmungsvoll, ohne ausgebranntes Bild.
- **Unterwasser:** Fülllicht, stärkere Scheinwerfer, hellere Unterwasser-Ambientfarbe und weniger Nebel für Lesbarkeit; Tiefenauge bei −96 m in Capture sichtbar; Test durchfährt Schacht mit allen Ringen bis zum Limit.
- **Titelkamera:** neue Komposition (Boot groß, Zitadelle rechts, Monde links oben) ersetzt die erste zu weite Aufnahme.
- **Bildjitter bei hoher Bildrate:** Bei 60-Hz-Physik und >60-Hz-Rendering (z. B. 120 Hz ProMotion/144 Hz) wurden Kamera, FX und Minimap aus rohen Physik-Ticks gespeist; das Boot schien relativ zur Kamera mit 60 Hz vor/zurück zu springen (bei 34 m/s 0,57 m pro Tick). Fix: 3D-Physikinterpolation, interpolierte Render-Transformation für alle Kamera-/FX-/UI-Verfolger, manuelle Kamera ohne Auto-Interpolation, Teleport-Reset. Nachweis: `artifacts/reports/jitter_report.md` – bei simulierten 30 Physik-TPS/60 Renderfps sinkt die Standardabweichung der Framedifferenz der Bootsprojektion von 6,23 px auf 0,31 px (Kameraabstand 0,53 m → 0,006 m). `tests/capture_runner.gd` enthält dafür die Suite `jitter` (optional `AETHER_JITTER_TPS=30`).
- **Wasserspiegelung fehlerhaft:** Der Spiegelpass war unter Wasser gespiegelt und wurde mit gleicher Screen-UV gesampelt, ohne die vertikale Spiegelung des Bildes auszugleichen; zusätzlich enthielt er die Unterwassersockel von Inseln und Felsen. Im Wasser standen Stadt und Berge scheinbar aufrecht, der Boots-Proxy wurde an falscher Stelle eingeblendet. Fix: `PlanarReflection` nutzt die eigentliche Spiegelkamera (Basis `MIRROR * cam.basis * MIRROR`, positive Determinante, kein Winding-Problem); der Wasser-Shader sampelt das Spiegelbild mit `vec2(SCREEN_UV.x, 1.0 - SCREEN_UV.y)` (entspricht der physikalisch korrekten Spiegelkamera `S*B`), Wellen-Distortion in Y gespiegelt. Zusätzlich clippt ein globaler Shader-Schalter `aether_reflection_clip` (Project Settings `[shader_globals]`, jeden Frame in `World._process` gesetzt: 1 wenn die Hauptkamera über Wasser ist) in Rock-, Seabed-, Kelp-, Coral_Emit- und Energy-Shadern Fragmente mit `v_world_pos.y < 0`, wenn `CAMERA_POSITION_WORLD.y < 0` – also nur im Spiegelpass. Unterwasser-Gameplay bleibt vollständig sichtbar. Damit stehen Berge/Stadt/Kämme auf dem Kopf, der Bootsschatten liegt direkt unter dem Boot und die Tiefenkörper verdecken die Reflexion nicht mehr. Screenshots: `race_start.png`, `rosenstacheln.png`, `knochenbogen.png` (neu erzeugt).

## 3. Automation & Testdesign

- `tests/run_tests.gd` (`SceneTree`-Skript, headless): erzeugt Settings-Node mit separater Testkonfiguration; prüft InputMap (Tastatur/Gamepad), Kurslayout, Wellensynchronität (Konstanten im Shader-Include), SaveData inkl. Versionsreset, Quality, Bootsphysik (Surface, Boost, Drift, Dive/Hold/Breach/Landung), RaceDirector per simulierten Tordurchgängen, inkl. falscher Reihenfolge/außerhalb der Breite/Respawn/free ride, Weltintegration und den 100-m-Tauchtest. 252 Checks, 0 Fehler. Es wird bei normalem Zeitmaßstab (Δt=1/60) gelaufen; der Suite-Aufruf setzt `Engine.time_scale=1.0`.
- `tests/capture_runner.gd`: manipuliert Director/Race/Boat/Camera für reproduzierbare Motive; `_pose_*` friert das Boot für Standbilder ein, HUD-Daten werden über `_set_race_info` gesetzt; Warten für Unterwasser-Blend/environment; Screenshot via RenderingServer.frame_post_draw. Suites: `core`, `quick`, `spot`, `landmarks`, `aspects`, `title`, `flow`, `jitter`; Ausgabeort `artifacts/screenshots` oder `--shots-dir=`. Die Suite `jitter` startet ein Autopilot-Rennen, wartet 4,5 s auf Reisegeschwindigkeit und schreibt 300 Frames (gemessen nach `RenderingServer.frame_post_draw`) mit roher und interpolierter Bootsposition, Kameraposition und projizierter Bootsposition nach `artifacts/reports/jitter_probe.csv`. Mit `AETHER_JITTER_TPS=30` lassen sich Sub-Tick-Sprünge verstärkt sichtbar machen; die `jitter_probe_*.csv` und `jitter_report.md` dokumentieren die Vorher/Nachher-Messung. Die Suite `flow` ist ein Ablauftest im echten Renderer: Sie löscht das `quick_start`-Flag, drückt die realen Titel-/Pause-/Einstellungs-Buttons und sendet `ui_accept`/`pause` als InputEventAction; er prüft 16 Schritte (Titel → Intro → Countdown → Rennen → Pause/Resume → Einstellungen → Titel → Freie Fahrt → Titel → Titel-Einstellungen) und speichert `flow_intro.png`/`flow_countdown.png`. Ergebnis: 16/16 OK in `artifacts/reports/flow_test_output.txt`.
- `tests/benchmark_runner.gd`: startet Quick-Start-Rennen mit Autopilot; 2,5 s Aufwärmen, 38 s Messung; sammelt Framezeiten (Wall-Clock), Draw Calls, Primitive, Objekte, Textur-/Buffer-/Video-Speicher, Moduszeiten, Maximalhöhe/-tiefe und beobachtete Passagen (`underwater`, `breach_air`, `sun_jump`). Ergebnis: `artifacts/reports/benchmark.json`.
- `tools/run_tests.sh [--with-race]`, `tools/capture.sh`, `tools/benchmark.sh`, `tools/run_game.sh`, `tools/build_assets.sh`; alle behandeln ein nicht beschreibbares `$HOME` (DSH-Sandbox) durch Fallback auf `.dsh_home`.
- **Zeitmaßstab:** Godot skaliert mit `Engine.time_scale` auch die Physik-Δt. Entwicklerproben nutzen 8× (Δt=0,133 s), um Rennen schneller zu testen; alle Finalnachweise (Benchmark, Autopilot) laufen mit Zeitmaßstab 1. Die Tor-/Sprunglogik wurde bei beiden Skalen geprüft.

## 4. Offene Punkte / bewusst nicht enthalten

- Native Exporte und Installer (keine Exportvorlagen in der Umgebung).
- Online-Bestenlisten, mehrere Strecken, Charakter-/Bootauswahl, Replays, Optionen für Barrierefreiheit jenseits der vorhandenen Einstellungen.
- Echter Mehrspieler- oder Geistermodus.
- Physischer Gamepad- und Audio-Hörtest; Performance auf anderer Hardware. Einmessen der Medaillenzeiten mit menschlichen Spielern.
- Ein Level-Editor/Authoring-Tool für neue Strecken (Kurslayout ist Code).

## 5. Herkunft

Alle Skripte, Shader, Modelle, Texturen, Musik- und Geräuschdateien wurden für dieses Projekt erstellt. `boat.png` diente ausschließlich als Stilreferenz (Formsprache, Farbwelt) und wird nicht als Textur oder Extrakt verwendet. Hochgeladene bzw. generierte Audiodateien sind synthetisch (keine Fremdproben).
