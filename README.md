# AETHERWAKE

**Hydrojet-Zeitfahren · Lir-Archipel · NACRE-7**

![AETHERWAKE – Titelbild](artifacts/screenshots/title.png)

*Drei Runden zwischen Rosenquarz, offener See und einem Himmel mit zwei Monden. Tauche unter die Tauchschwelle, springe über die Riffkämme, finde deine Linie.*

AETHERWAKE ist ein Third-Person-Arcade-Rennspiel für **Godot 4.7.2** mit einer komplett in **Blender 5.2** und prozedural erzeugten Assetwelt: futuristisches Hydrojet-Boot, außerirdisches Archipel, reflektierendes Wasser, Unterwasser- und Sprungpassagen, deutsches UI und synthetisiertes Audio.

## Auf einen Blick

- **Rennmodus „Zeitfahren“:** 3 Runden · 10 Tore · ca. 1,88 km pro Runde · optionaler Tieftauchpfad mit 3 Ringen bis −96 m
- **Boot NACRE-7:** 53.000 Dreiecke (Hero), 16.686 Dreiecke (LOD1), riggesteuerte Hydrofoils, Glasblase mit Cockpit, Leuchtlinien, Scheinwerfer
- **Fahren & Physik:** Waveloaded-Oberfläche, Drift, Boost mit Flow, drei Strömungen, Tauchen bis exakt 100 m, Breach-Sprünge über 5,0 m und 5,6 m hohe Riffkämme. Unter Wasser wirkt das Boot wie ein Ball: **Q hält es unten, Q loslassen lässt es durch Auftrieb von selbst aus dem Wasser springen** – E gibt es als Sprungtaste nicht mehr
- **Welt:** 41 GLB-Modelle, 11 Textursätze, 4096×2048-HDR-Himmel mit Sonne und zwei Monden, Unterwasser-Environment, Partikel, Kielwasser
- **Wasserspiegelung:** planarer Spiegelpass, vertikal korrekt invertiert; Wellen verzerren das Spiegelbild, Unterwasser-Geometrie wird im Spiegelpass geclippt, damit nur echte oben sichtbare Objekte (Boot, Tor, Kämme, Stadt) gespiegelt werden
- **Audio:** 34 WAV-Dateien (~301 s): Titel- und Rennmusik, zwei Ambiences, fünf Engine-/Wasser-Loops, 24 SFX; Busse, Crossfades, Unterwasser-Lowpass
- **UI:** Titel, HUD (Timer, Runde, Zieltor, Minimap, Tiefenmesser, Flow, Lageanzeige, Hinweise), Countdown, Pause, Einstellungen, Ergebnisse, Medaillen – vollständig auf Deutsch
- **Flüssige Darstellung:** 3D-Physikinterpolation entkoppelt die 60-Hz-Physik von der Bildwiederholrate (100/120/144 Hz); Kamera, FX und Minimap folgen dem interpolierten Render-Transform des Boots
- **Automation:** 261 Headless-Prüfungen, 16-stufiger Menü-/Ablauftest, Autopilot-Renner, 1080p-Benchmark, Jitter-Probe, Capture-Runner für 12 Kernmotive und Randformat-Aufnahmen

## Schnellstart

Voraussetzung: Godot **4.7.2** (Forward+). Auf macOS liegt es standardmäßig unter `/Applications/Godot.app/Contents/MacOS/Godot`.

```bash
./tools/run_game.sh
```

Alternativ `project.godot` in Godot öffnen und **F5** drücken; die Startszene ist `scenes/main.tscn`. Beim ersten Start werden die Assets importiert (einige Sekunden). Ein anderer Godot-Pfad lässt sich über `GODOT_BIN=/pfad/zu/Godot` setzen. Die Skripte in `tools/` sind relativ zum Projektordner portabel. Für eine frische Kopie ohne `.godot`-Cache: `GODOT_BIN=… tools/run_game.sh` importiert automatisch.

### Steuerung

| Aktion | Tastatur | Gamepad |
|---|---|---|
| Gas / Bremse & Rückwärts | **W** / **S** | RT / LT |
| Lenken | **A** / **D** | linker Stick |
| Tauchen / unten halten | **Q** (gedrückt halten) | LB (gedrückt halten) |
| Drift (lädt Flow) | **Leertaste** | A |
| Boost (verbraucht Flow) | **Shift** | X |
| Zurück zum letzten Tor | **R** | Y |
| Pause / zurück | **Esc** | Start / B |

Die Belegung wird in `src/autoload/settings.gd` programmatisch angelegt. **Q ist der einzige Tiefen- und Sprungschalter:** gedrückt halten hält das Boot unter Wasser, loslassen lässt es durch Auftrieb aufsteigen und aus dem Wasser springen. Es gibt keinen separaten Steigen-/Sprungknopf (E/RB ist nicht belegt), keinen Oberflächen-Hop und keinen Lift in der Luft. Gamepad-Achsen und -Tasten sind gemappt und getestet (InputMap-Tests), ein physisches Gamepad wurde jedoch nicht auf echter Hardware gespielt.

### Einstellungen

Lautstärken (Master, Musik, Effekte & Ambiente), Qualität (Niedrig / Mittel / Hoch), Vollbild, Kamera-Wackeln und Lenk-Empfindlichkeit. Änderungen greifen sofort und werden lokal gespeichert (`user://aetherwake_settings.cfg`). Bestzeiten, Medaillen und Tiefenrekord liegen in `user://aetherwake_records.cfg`.

## Spielablauf & Strecke

Im **Zeitfahren** startet das Boot auf dem Grid hinter der Startlinie (G0) und fährt drei Runden. Die Tore werden in der Reihenfolge G1 → G9 → G0 gezählt; ein Bildschirm-Hinweis und die goldene Lichthülle führen zum nächsten Tor. Nur die letzten Tore zählen für die Rundenzeit; das beste Ergebnis wird mit Medaille gespeichert:

- **Gold** bis 2:45,000 · **Silber** bis 3:10,000 · **Bronze** für jedes gültige Ziel
- Medaillen-Zeiten: `MEDAL_GOLD_MS = 165000`, `MEDAL_SILVER_MS = 190000` in `src/race/course_layout.gd`

Besonderheiten der 1883 m langen Runde:

1. **Knochenbogen (G1)** – großer weißer Rippenbogen von 54 m Breite und 32 m Höhe über der Rinne.
2. **Rosenstacheln (G2–G3)** – Slalom durch versetzte 38–75 m hohe Rosenquarz-Nadeln.
3. **Tauchschwelle (G4)** – die einzige Durchfahrt unter der Felsbrücke liegt bei **−18 m**; der Tauchgraben ist r ≈ 100 m weit und bis −40 m tief.
4. **Glasrinne (G5)** – flaches Korallenriff mit Strömung.
5. **Riffkamm I (s = 1154 m, 5,0 m hoch)** und **Riffkamm II (s = 1784 m, 5,6 m hoch)** – nur durch Tauchen zu überwinden: Q hält das Boot unten, rechtzeitig loslassen lässt es durch Auftrieb als Breach-Sprung über den Kamm fliegen. Die Sprungtasche zwischen Tor und Kamm ist 95 m lang.
6. **Sturmsporn (G8)** – Haarnadelkurve um einen Sea Stack; **Schleierkurve (G7)** und die Spornströmungen belohnen Flow-Aufbau.

**Unterwasser-Auftrieb.** Unter Wasser ist Q der einzige Tiefen-Schalter: Solange Q gedrückt ist, wird das Boot nach unten gedrückt und bleibt unten. Lässt man Q los, wirkt Auftrieb (Ziel +13,5 m/s, 28 m/s²); das Boot steigt von selbst auf und schießt als Breach-Sprung aus dem Wasser. Es gibt keinen E-Sprung, keinen Oberflächen-Hop, keine neutrale Tiefenposition und keinen Lift in der Luft – die einzige Möglichkeit zu springen ist, vorher abzutauchen und Q rechtzeitig loszulassen.

**Flow & Drift.** Driften mit Geschwindigkeit, Torpassagen, Strömungen und Tiefenringe laden den Flow von 0 auf 100. Ab 15 Flow kann der Boost gezündet werden (bis 52 m/s statt 34 m/s, 30 Flow/s Verbrauch). Flow ist zugleich die Währung für die beste Linie.

**Tiefenauge.** Freiwilliger Unterwasser-Schacht bei (55, −275). Nach dem Passieren von G5 kann man nach Süden abdrehen, Q halten und durch goldene Ringe bei **−35 m, −65 m und −96 m** bis zum Tiefenlimit tauchen. Ein hartes Limit bei **100,0 m** schützt das Boot; die letzten 8 m bremsen weich ab. Solange Q gedrückt bleibt, bleibt das Boot unten; beim Loslassen steigt es automatisch auf und schießt aus dem Wasser. Der tiefste Punkt zählt für den Tiefenrekord (aktuell maximal 100 m).

**Freie Fahrt.** Erkundung ohne Zeitdruck und ohne Rundenzähler; alle Tore geben Flow, Tiefenringe und Rekord bleiben aktiv.

### Streckenlayout

Maßgeblich ist `src/race/course_layout.gd` (Mittellinie 1883,27 m). Tore (s-Werte): G0 0 · G1 175,5 · G2 343,5 · G3 498,0 · G4 678,0 · G5 862,5 · G6 1059,0 · G7 1242,0 · G8 1441,5 · G9 1689,0. Die Oberflächentore haben eine Öffnung von −2,0 bis +8,0 m, damit Wellentäler zuverlässig zählen; das Unterwassertor reicht von −22,5 bis −13,5 m. `docs/ASSET_SPEC.md` enthält den korrigierten Weltlayout-Abschnitt, `docs/IMPLEMENTATION.md` die Architektur.

## Screenshots

Die folgenden Bilder entstammen dem echten Forward+-Renderer (Metal) und wurden mit `tools/capture.sh` erzeugt. Der Titelscreenshot zeigt den Rekord aus dem Autopilot-Referenzlauf (2:57,550 · Silber); bei einem frischen Spielerprofil stehen dort Platzhalter. Weitere Aufnahmen, inklusive Pause, Einstellungen und Ergebnis, liegen in `artifacts/screenshots/`.

| | |
|---|---|
| ![Start mit HUD](artifacts/screenshots/race_start.png) **Start mit HUD** | ![Rosenstacheln](artifacts/screenshots/rosenstacheln.png) **Rosenstacheln** |
| ![Breach über Riffkamm I](artifacts/screenshots/sprung_riffkamm.png) **Breach-Sprung über Riffkamm I** | ![Tauchschwelle unter Wasser](artifacts/screenshots/tauchschwelle_unterwasser.png) **Unter der Tauchschwelle** |
| ![Tiefenauge](artifacts/screenshots/tiefenauge.png) **Tiefenauge bei −96 m** | ![Knochenbogen](artifacts/screenshots/knochenbogen.png) **Knochenbogen** |

Weitere Motive: `title.png`, `tauchschwelle.png`, `hud_rennen.png`, `pause.png`, `einstellungen.png`, `ergebnis.png`, `flow_intro.png`, `flow_countdown.png`. Die 16:9-Serie wird mit `tools/capture.sh core 1920x1080` erstellt; die Randformate mit `tools/capture.sh aspects 2560x1080` und `tools/capture.sh aspects 1440x900` (Dateien dann mit auflösungspräfix, z. B. `aspect_2560x1080_title.png`).

## Nachweise & Tests

| Prüfung | Ergebnis | Datei |
|---|---|---|
| Headless-Testsuite | **261/261 Prüfungen bestanden** in 9 Gruppen | `artifacts/reports/tests_output.txt` |
| Menü- und Ablauf-Test (echter Renderer) | **16/16 Schritte**: Titel → Intro → Countdown → Rennen → Pause → Einstellungen → Titel → Freie Fahrt → Titel (echte Buttons/Input-Aktionen) | `artifacts/reports/flow_test_output.txt` |
| Autopilot (Ball-Auftrieb, Q-only), 3 Runden, Zeitmaßstab 1 | **3 gültige Runden in 2:57,550** (59,817 / 59,467 / 58,267 s), Silber, 21,36 m Tiefe, Exit 0 | `artifacts/reports/autopilot_race_output.txt` |
| Renderer-Benchmark 1920×1080, Hoch | **60,68 fps** Durchschnitt, p95 21,40 ms, p99 23,20 ms, max 30,19 ms, **0** Frames > 33 ms | `artifacts/reports/benchmark.json` |
| Jitter-Probe (30 Physik-TPS, 60 Renderfps, 34 m/s) | Projektion schwankt **6,23 px → 0,31 px** (Std.), Kameraabstand **0,53 m → 0,006 m** | `artifacts/reports/jitter_report.md` |
| Audio-Validierung | 34/34 WAVs, 48 kHz/16 Bit, alle Loopnähte klickfrei, Peak ≤ −1,5 dBFS | `artifacts/reports/audio_report.json` |
| Asset-Vorschauen | Boot, Terrain, Strukturen, Audio und Texturen | `artifacts/asset_previews/` |

**Autopilot-Rennen.** Der Autopilot steuert die volle Runde nur über Eingaben – jetzt mit dem neuen Ball-Auftrieb: Er hält Q zum Abtauchen unter G4 und über den Riffkämmen und lässt Q rechtzeitig los, damit der Auftrieb das Boot aus dem Wasser springt. Der Referenzlauf mit normalem Zeitmaßstab (Δt = 1/60 s) beendet das Rennen mit **2:57,550** (Runden 59,817 / 59,467 / 58,267 s, beste Runde 58,267 s, Tiefe 21,36 m, Medaille **Silber**) und Exit-Code 0. 36 Autopilot-Aktionswechsel, 10 Tore pro Runde. Die vollständige Ausgabe mit `AETHERWAKE_RESULT` steht in `artifacts/reports/autopilot_race_output.txt`. Ein beschleunigter Lauf (Zeitmaßstab 4) bestätigte die neue Logik zuvor (2:56,200).

**Was die 261 Tests abdecken.** Streckenlayout (Tore, Öffnungen, Riffkämme, Strömungen, Ringe, Roundtrips), Wellenfeld samt identischer Shader-Konstanten, Rekord- und Versionslogik, Qualitätsprofile, Eingabebelegung für Tastatur und Gamepad, Boot-Physik (Oberfläche, Steuern, Drift, Boost, Q-Tauchen, gehaltenes Q drückt tiefer, Loslassen startet Auftrieb und Breach, ballistische Luftphase, Landung), Renndirektor (Torreihenfolge, Fehlversuche, Runden, Ziel, Respawn, Freie Fahrt), Weltintegration (alle Assets, Material-Mapping, Kollisionen) und ein Tauchgang vom Tiefenauge bis 100 m mit allen drei Ringen und Rückkehr an die Oberfläche. Der Testlauf dauert ca. 50 s:

```bash
./tools/run_tests.sh                 # 261 Headless-Prüfungen
./tools/run_tests.sh --with-race     # zusätzlich Autopilot-Rennen (ca. 3 min, normaler Zeitmaßstab)
./tools/benchmark.sh                 # 1080p-Benchmark, ~45 s
./tools/capture.sh core 1920x1080    # Screenshot-Serie
./tools/capture.sh flow 1920x1080    # Klick-/Ablauftest der Menüs (16 Schritte, echte Buttons & Input-Aktionen)
```

**Benchmark-Details.** Apple M5 (Apple9), macOS 26.5.1, Metal 4.0, Forward+, 1920×1080, Qualität „Hoch“; die zitierte Messung lief 38,0 s nach 2,5 s Aufwärmphase über 2306 Frames. Mean 533,1 Draw Calls (max 690), 819.708 Dreiecke im Schnitt (max 1.222.919), Video-Speicher max 575 MB, Textur-Speicher max 386 MB. Enthalten waren Oberfläche, Unterwasserpassage (max. 20,97 m Tiefe) und der Sprung über Riffkamm I (max. 8,83 m Höhe). Vsync war ausgeschaltet; unter macOS schwankten Wiederholungsläufe desselben Stands zwischen ~60 und ~71 fps Ø (p99 19–24 ms, einzelne externe Ausreißer bis 0,9 s). Der zitierte Lauf hat 0 Frames über 33 ms; die Messung belegt stabile 60 fps, nicht die Reserve darüber hinaus. Andere Hardware wurde nicht vermessen.

## Projektstruktur

```
scenes/main.tscn                 Startszene (GameDirector)
src/core/                       GameDirector, Quality, SaveData, Layer
src/boat/                       Boot-Physik, Tuning, Visuals, Kamera, Input, Autopilot
src/race/                       Kurslayout, Tor-/Hindernis-Specs, RaceDirector
src/world/                      World, WorldBuilder, MaterialBinder, Custom-Shader
src/water/                      Wasser, Wellenfeld, Planarspiegelung, Strömungsshader
src/fx/                         Kielwasser, Gischt, Blasen
src/ui/                         Titel, HUD, Minimap, Tiefenmesser, Pause, Einstellungen, Ergebnisse
src/autoload/                   Settings, AudioDirector
assets/models/                  Boot, Terrain (25), Strukturen (14) inkl. Kollisions-GLBs
assets/textures/, assets/sky/   11 Textursätze, HDR-Himmel + config
assets/audio/                   34 WAV-Dateien + Import-Metadaten
assets/blender/                 Quell-.blend-Dateien und HDR-Quellpanorama
tools/blender/, tools/textures/, tools/audio/   Reproduzierbare Generatoren
tools/*.sh                      Start-, Test-, Capture-, Benchmark-, Build-Skripte
tests/                          run_tests.gd, capture_runner.gd, benchmark_runner.gd
artifacts/screenshots/          Motivaufnahmen (echter Renderer)
artifacts/reports/              Tests, Benchmark, Autopilot, Audio-Validierung
docs/                           ASSET_SPEC.md, IMPLEMENTATION.md
```

## Assets neu bauen (optional)

Die gespeicherten Assets sind vollständig enthalten; ein Neubau ist nicht nötig. Die Quellen sind reproduzierbar:

```bash
FAST=1 ./tools/build_assets.sh     # ohne Vorschau-Renderings, schneller
./tools/build_assets.sh            # inklusive aller Preview-Renderings (deutlich länger)
```

Das Skript nutzt `assets/blender/`-Quellen bzw. die Generator-Skripte: Audio (`tools/audio/generate_audio.py`), Texturen (`tools/textures/generate_textures.py`), Boot (`tools/blender/build_boat.py`), Strukturen (`build_structures.py`), Terrain (`build_terrain.py`), Himmel (`build_sky.py`). Der Himmel wird anschließend mit `tools/textures/compress_sky_for_godot.py` für Echtzeit komprimiert: Die Original-HDR hat lineare Spitzen von ~104 und würde in Godot zu massive Bloom führen; die Spielkopie begrenzt die Spitzen weich auf ~6. Das Original liegt unter `assets/blender/lir_sky_source.hdr`.

Für den Godot-Import gilt: Alle 3D-Assets stehen unter `assets/`, `tools/`, `artifacts/` und `docs/` mit `.gdignore`, nur `tests/` wird als Skriptordner geladen. Texturen haben Mipmaps (LOD/Anisotropie) aktiviert; Normal-/Roughness-Karten werden in den Custom-Shadern selbst dekodiert.

## Debug- und Automationsflags

Alle Flags werden nach `--` an Godot übergeben, z. B. `godot --path . -- --autopilot`.

- `--autopilot` – Autopilot statt Spielereingaben; `--auto-race` / `--auto-free` starten den Modus automatisch; `--quick-start` überspringt Intro und Countdown; `--exit-on-finish` beendet den Prozess nach der Ergebnisanzeige
- `--progress` – sekündlicher Fortschritt (`[PROGRESS] …`); `--ap-debug` – Aktionswechsel des Autopiloten
- `--timescale=<n>` – Zeitraffer für Entwicklerproben (ändert auch die Physik-Δt; gültige Finalmessungen laufen mit 1)
- `--capture=<suite>` – Screenshot-Lauf (Suites `core`, `quick`, `spot`, `landmarks`, `aspects`, `title`); `--shots-dir=<pfad>` ändert das Ziel
- `--benchmark` – Benchmark-Run; `--report=<res://…>` ändert den Reportpfad
- Debug-Runner liegen unter `tests/` (von Godot geladen) und werden von `GameDirector._maybe_start_debug_runner()` gestartet.

## Grenzen & ehrliche Hinweise

- **Kein natives Bundle** (`.app`/`.exe`) ausgeliefert: In der Build-Umgebung waren keine Godot-Exportvorlagen installiert. Das Projekt startet vollständig über Godot bzw. `tools/run_game.sh`; der Windowtitel lautet „AETHERWAKE“.
- **Kein menschlicher Spieltest.** Balance, Schwierigkeit und „Game Feel“ sind über Autopilot, Physik-Tests und Renderaufnahmen abgesichert, aber nicht von einem Menschen am Controller/Keyboard gespielt. Insbesondere die Gold-Zeit (2:45) erfordert Boost- und Flow-Optimierung; der Autopilot (ohne Boost) fährt 2:57,550 und erhält Silber.
- **Gamepad** ist vollständig in der InputMap hinterlegt und getestet, aber es stand kein physisches Gamepad zur Verfügung.
- **Audio** wurde offline messtechnisch geprüft (Pegel, Loops, Clicks, Mix-Simulation) und im Godot-Projekt verdrahtet; eine Abhörprüfung auf einer echten Anlage fand nicht statt. Die Endlautstärke kann im Einstellungsmenü angepasst werden.
- **Benchmark** nur auf Apple M5, 1080p, Qualität Hoch. Die ~60 fps sind stabil, aber nicht mit einer Reserve-Angabe für andere GPUs gleichzusetzen; Wiederholungsläufe streuten durch die Umgebung sichtbar.
- **Stil**: Das Spiel ist bewusst stilisierte Science-Fantasy. `boat.png` diente nur als Stilreferenz, es wurden keine Bild- oder Audioinhalte daraus extrahiert. Alle Assets sind für dieses Projekt erzeugt (Blender, Python/NumPy/OpenCV, Godot-Shader).
- Die Tiefenringe sind ein optionaler Freiwilligen-Pfad; die reguläre Runde benötigt nur das Unterwassertor bei −18 m.
- Lokale Bestenliste (eine Strecke) pro Benutzerprofil; keine Online-Ranglisten.

## Werkzeuge & Versionen

- Godot Engine 4.7.2 stable (Forward+, Metal 4.0)
- Blender 5.2.2 LTS (Modelle, Terrain, Strukturen, HDR-Himmel; Cycles/EEVEE für Asset-Vorschauen)
- Python 3 / NumPy / OpenCV 4.10 für prozedurale Audio- und Texturgeneratoren und HDR-Kompression
- macOS 26.5.1, Apple M5, 36 GB RAM (Entwicklungs- und Messumgebung)

---

*AETHERWAKE – Vertikalschnitt 1.0 · Projektordner: `/Users/caboe/project/future_boat`*
