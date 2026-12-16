# Jitter-Nachweis: Darstellung des Boots in der Kamera

## Symptom

Das Boot wirkte in der Folgeansicht wie ein schnelles Vor- und Zurückspringen (deutlich häufiger als 1 Hz). Das trat besonders auf Displays mit mehr als 60 Hz auf (ProMotion/100–144 Hz), während die Physik mit 60 TPS läuft.

## Ursache

Die Bootsposition wird von einem Custom-Integrator in festen 60-Hz-Physik-Ticks fortgeschrieben. Vor dem Fix lasen `CameraRig`, `BoatFX` und `Minimap` in `_process` rohe Tick-Werte (`boat.global_position`, `boat.forward_dir()`), und `physics/common/physics_interpolation` war aus. Auf einem 120-Hz-Display aktualisiert die Kamera also zweimal pro Tick, während das Ziel (und die gezeichnete Bootstransform) nur einmal pro Tick springt. Bei 34 m/s entspricht ein Tick 0,57 m; der Abstand Boot–Kamera oszillierte mit der Physikrate. Dieselbe Kinetik betrifft die minimale Bootsprojektion im Bild (Standardabweichung der Framedifferenz 6,2 px im reproduzierten 30-TPS-Test).

## Fix

- `project.godot`: `physics/common/physics_interpolation=true` (Physik bleibt 60 TPS).
- `Boat.get_global_transform_interpolated()`, `render_position()`, `render_forward()`, `render_right()`.
- `CameraRig` nutzt die interpolierte Bootsposition/-Blickrichtung für Follow-Ziel, Zielpunkt, Kollisionsanker und Ergebnisorbit.
- `CameraRig.camera.physics_interpolation_mode = OFF` (Kamera wird jeden Frame manuell gesetzt, sonst doppelte Glättung).
- `BoatFX` (Stern, Gischt, Blasen), `Minimap` und HUD-Abstandsprüfung nutzen die interpolierten Render-Werte; Partikel-Emitter sind von Auto-Interpolation ausgenommen.
- Wasseroberfläche (4-m-Snap in `_process`), Spiegelkamera und Foil-Animationen ebenfalls `PHYSICS_INTERPOLATION_MODE_OFF`.
- `Boat._apply_placement()` ruft nach einem Teleport `reset_physics_interpolation()` auf, damit nicht über die Karte interpoliert wird.
- Physik-/Spielregellogik (`RaceDirector`, `AutopilotInput`, Tore, Kollisionen) bleibt unverändert auf den rohen Tick-Werten.

## Messung

Probe: `tests/capture_runner.gd`, Suite `jitter`. Godot 4.7.2, Metal/Forward+, Apple M5, 1600×900. Fahrzustand: Autopilot, Geradeausfahrt mit 34 m/s, 4,5 s nach Rennstart; 300 Frames; Abtastung nach `RenderingServer.frame_post_draw`. Die Probe projiziert die **interpolierte** Bootsposition mit der Kamera des gezeichneten Frames und vergleicht die Framedifferenzen von Bildschirm-Y (Bootsmitte) sowie des Längsabstands Boot–Kamera.

Um den Sub-Tick-Effekt ohne 120-Hz-Monitor reproduzierbar zu machen, wurde die Physik auf 30 TPS verringert (`AETHER_JITTER_TPS=30`), das Rendern bleibt bei 60 fps. Dann hat jeder zweite Frame einen Physikschritt; genau die Bedingung, die auf einem 120-Hz-Display bei 60 TPS auftritt.

| Variante | Bildschirm-Y-Differenz Std. | Längsabstand Boot–Kamera Std. |
|---|---|---|
| Vorher: Interpolation aus, 30 TPS / 60 Renderfps | **6,225 px** | **0,532 m** |
| Nachher: Interpolation an, 30 TPS / 60 Renderfps | **0,307 px** | **0,006 m** |
| Nachher: Interpolation an, 60 TPS / 60 Renderfps | 0,300 px | 0,005 m |

Damit ist der 60-Hz-Sub-Tick-Jitter (30-TPS-Stresse) um Faktor ~20 kleiner und liegt auf dem Niveau des normalen 60-TPS-Betriebs; übrig bleibt die gewollte, langsame Wellenbewegung (≈1 Hz).

Dateien: `jitter_probe_pre_tps30.csv`, `jitter_probe_tps30.csv`, `jitter_probe_tps60.csv`; die Probe-Ausgabe nennt Einstellung und TPS.

## Regressionen

- Headless-Testsuite: 261/261 bestanden (Physik/Regellogik unverändert).
- Menü-/Ablauftest im echten Renderer: 16/16 Schritte bestanden.
- Core-Screenshots 1920×1080 neu erzeugt; Benchmark erneut gelaufen (siehe `benchmark.json`).
- Der Jitter-Fix ist rein renderseitig; keine Änderungen an Bootstuning, Rennlogik oder Kollisionen.

## Restlicher Prüfpunkt

Die tatsächliche Displaywiederholrate des Spielers konnte in dieser Hintergrund-Sitzung nicht gemessen werden (Godot-Fenster im Hintergrund werden hier bei ~60 Hz präsentiert). Der Effekt wurde deshalb über 30 TPS / 60 Renderfps reproduziert. Bei der nächsten echten Fahrt auf dem hochauflösenden Display sollte die Bootsbewegung ruhig relativ zur Kamera bleiben; falls nicht, bitte Bildwiederholrate und Beobachtungsstelle (z. B. bei Boost oder in Kurven) nennen.
