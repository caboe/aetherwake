extends CanvasLayer
class_name UIRoot
## Owns all screens and settings/pause overlays. Emits intent signals; it never
## changes game state directly.

signal start_race_requested
signal start_free_ride_requested
signal quit_requested
signal resume_requested
signal restart_requested
signal title_requested
signal results_retry_requested
signal results_free_ride_requested
signal results_title_requested
signal settings_state_changed(open: bool)

var title_screen: TitleScreen
var hud: HUD
var pause_menu: PauseMenu
var settings_menu: SettingsMenu
var results_screen: ResultsScreen
var _course: CourseLayout
var _boat: Boat
var _race: RaceDirector
var _world: World
var _records: SaveData
var _settings_context: String = ""
var _built: bool = false

func _ready() -> void:
	layer = 10
	process_mode = Node.PROCESS_MODE_ALWAYS

func setup(course: CourseLayout, boat: Boat, race: RaceDirector, world: World, records: SaveData) -> void:
	_course = course
	_boat = boat
	_race = race
	_world = world
	_records = records
	if _built:
		return
	_built = true
	title_screen = TitleScreen.new()
	title_screen.name = "TitleScreen"
	add_child(title_screen)
	UIKit.fill_parent(title_screen)
	title_screen.visible = false
	hud = HUD.new()
	hud.name = "HUD"
	add_child(hud)
	UIKit.fill_parent(hud)
	hud.setup(course, boat, race, world)
	hud.visible = false
	pause_menu = PauseMenu.new()
	pause_menu.name = "PauseMenu"
	add_child(pause_menu)
	UIKit.fill_parent(pause_menu)
	pause_menu.visible = false
	settings_menu = SettingsMenu.new()
	settings_menu.name = "SettingsMenu"
	add_child(settings_menu)
	UIKit.fill_parent(settings_menu)
	settings_menu.visible = false
	results_screen = ResultsScreen.new()
	results_screen.name = "ResultsScreen"
	add_child(results_screen)
	UIKit.fill_parent(results_screen)
	results_screen.visible = false

	title_screen.start_race_requested.connect(func() -> void: start_race_requested.emit())
	title_screen.start_free_ride_requested.connect(func() -> void: start_free_ride_requested.emit())
	title_screen.settings_requested.connect(func() -> void: open_settings("title"))
	title_screen.quit_requested.connect(func() -> void: quit_requested.emit())
	pause_menu.resume_requested.connect(func() -> void: resume_requested.emit())
	pause_menu.restart_requested.connect(func() -> void: restart_requested.emit())
	pause_menu.title_requested.connect(func() -> void: title_requested.emit())
	pause_menu.settings_requested.connect(func() -> void: open_settings("pause"))
	settings_menu.closed.connect(_on_settings_closed)
	results_screen.retry_requested.connect(func() -> void: results_retry_requested.emit())
	results_screen.free_ride_requested.connect(func() -> void: results_free_ride_requested.emit())
	results_screen.title_requested.connect(func() -> void: results_title_requested.emit())

func _release_focus() -> void:
	var owner := get_viewport().gui_get_focus_owner()
	if owner != null:
		owner.release_focus()

func refresh_records(records: SaveData) -> void:
	_records = records
	if title_screen != null:
		title_screen.set_records(records)

func show_title(records: SaveData) -> void:
	_records = records
	if hud != null:
		hud.visible = false
		hud.clear_toasts()
	if pause_menu != null:
		pause_menu.close()
	if results_screen != null:
		results_screen.close()
	if settings_menu != null:
		settings_menu.close()
		_settings_context = ""
	if title_screen != null:
		title_screen.visible = true
		title_screen.set_records(records)
		title_screen.set_interactive(true)
		title_screen.focus_first.call_deferred()

func prepare_run_ui(free_mode: bool) -> void:
	if title_screen != null:
		title_screen.visible = false
		title_screen.set_interactive(false)
	if pause_menu != null:
		pause_menu.close()
	if results_screen != null:
		results_screen.close()
	if settings_menu != null:
		settings_menu.close()
		_settings_context = ""
	if hud != null:
		hud.set_free_mode(free_mode)
		hud.clear_toasts()
		hud.hide_cinematic()
		hud.set_gameplay_visible(true)
		hud.visible = true

func show_pause() -> void:
	if pause_menu != null:
		pause_menu.open()

func hide_pause() -> void:
	if pause_menu != null:
		pause_menu.close()

func show_results(result: Dictionary, flags: Dictionary, records: SaveData) -> void:
	_records = records
	if hud != null:
		hud.visible = false
		hud.clear_toasts()
	if pause_menu != null:
		pause_menu.close()
	if title_screen != null:
		title_screen.visible = false
		title_screen.set_interactive(false)
	if results_screen != null:
		results_screen.open(result, flags, records)

func hide_results() -> void:
	if results_screen != null:
		results_screen.close()

func open_settings(context: String) -> void:
	if settings_menu == null:
		return
	_settings_context = context
	if context == "title" and title_screen != null:
		title_screen.visible = false
		title_screen.set_interactive(false)
	elif context == "pause" and pause_menu != null:
		pause_menu.close()
	settings_menu.open()
	settings_state_changed.emit(true)

func _on_settings_closed() -> void:
	if _settings_context == "title":
		if title_screen != null:
			title_screen.visible = true
			title_screen.set_records(_records)
			title_screen.set_interactive(true)
			title_screen.focus_first.call_deferred()
	elif _settings_context == "pause":
		if pause_menu != null:
			pause_menu.open()
	_settings_context = ""
	settings_state_changed.emit(false)

func is_settings_open() -> bool:
	return settings_menu != null and settings_menu.visible

func is_pause_open() -> bool:
	return pause_menu != null and pause_menu.visible

func hide_all() -> void:
	if title_screen != null:
		title_screen.visible = false
		title_screen.set_interactive(false)
	if hud != null:
		hud.visible = false
	if pause_menu != null:
		pause_menu.close()
	if results_screen != null:
		results_screen.close()
	if settings_menu != null:
		settings_menu.close()
	_release_focus()
