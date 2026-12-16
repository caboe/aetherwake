extends Resource
class_name BoatTuning
## All handling constants of NACRE-7 in one place. Values are start values and are tuned with the autopilot.

@export_group("Hull")
@export var mass: float = 1200.0

@export_group("Flow / Boost")
@export var flow_max: float = 100.0
@export var flow_start: float = 20.0
@export var flow_gate: float = 12.0
@export var flow_boost_cost: float = 30.0
@export var flow_boost_min: float = 15.0
@export var flow_current: float = 20.0
@export var flow_ring: float = 25.0
@export var flow_collision_loss: float = 40.0
@export var flow_jump_bonus: float = 15.0
@export var flow_hard_landing_loss: float = 20.0
@export var drift_flow_rate: float = 18.0

@export_group("Surface")
@export var surface_max_speed: float = 34.0
@export var surface_boost_speed: float = 52.0
@export var surface_accel: float = 15.0
@export var surface_boost_accel: float = 26.0
@export var surface_brake: float = 30.0
@export var surface_reverse_speed: float = 9.0
@export var surface_reverse_accel: float = 8.0
@export var surface_coast_decel: float = 3.2
@export var surface_lateral_grip: float = 7.5
@export var drift_lateral_grip: float = 1.6
@export var surface_yaw_rate: float = 1.75
@export var drift_yaw_multiplier: float = 1.45
@export var drift_min_speed: float = 12.0
@export var drift_bank: float = 0.34
@export var bank_angle: float = 0.26
@export var current_speed_bonus: float = 4.0
@export var wave_follow_gain: float = 5.5
@export var wave_follow_max_vy: float = 3.0
@export var wave_follow_rate: float = 75.0
@export var surface_pitch_rate: float = 5.0
@export var surface_roll_rate: float = 5.5

@export_group("Dive / Hop")
@export var dive_min_speed: float = 10.0
@export var dive_sink_speed: float = 5.0
@export var dive_submerge_margin: float = 0.9
@export var dive_grace: float = 0.06
@export var hop_min_speed: float = 22.0
@export var hop_velocity: float = 6.4
@export var hop_cooldown: float = 0.9
@export var hop_pitch: float = 0.2

@export_group("Submerged")
@export var submerged_max_speed: float = 27.0
@export var submerged_boost_speed: float = 36.0
@export var submerged_accel: float = 15.0
@export var submerged_boost_accel: float = 24.0
@export var submerged_brake: float = 24.0
@export var submerged_reverse_speed: float = 7.0
@export var submerged_reverse_accel: float = 7.0
@export var submerged_coast_decel: float = 4.5
@export var submerged_lateral_grip: float = 4.0
@export var submerged_yaw_rate: float = 1.35
@export var submerged_max_climb: float = 13.5
@export var submerged_max_dive: float = 11.0
@export var submerged_vertical_accel: float = 28.0
@export var submerged_depth_soft_zone: float = 8.0
@export var surface_bob_velocity_suppress: float = 1.8
@export var breach_min_vertical_speed: float = 2.2
@export var air_max_reward_peak: float = 2.8

@export_group("Air")
@export var air_gravity: float = 10.5
@export var air_lift_factor: float = 0.10
@export var air_drag_horizontal: float = 0.025
@export var air_yaw_rate: float = 0.32
@export var air_pitch_rate: float = 2.6
@export var air_pitch_max: float = 0.42
@export var air_roll_rate: float = 2.5
@export var air_roll_max: float = 0.35
@export var air_clean_pitch: float = 0.26
@export var air_clean_vertical_speed: float = 14.0
@export var air_clean_roll: float = 0.55
@export var air_speed_retention_clean: float = 0.97
@export var air_speed_retention_hard: float = 0.76
@export var air_dive_threshold_pitch: float = -0.22
@export var air_dive_threshold_vertical: float = -16.0
@export var air_reward_peak: float = 2.8
@export var air_reward_time: float = 1.0

@export_group("Depth")
@export var depth_limit: float = 100.0
@export var depth_warning: float = 85.0

@export_group("Limits & Cleanup")
@export var collision_speed_retention: float = 0.65
@export var collision_cooldown: float = 0.35
@export var collision_min_speed: float = 3.5
@export var landing_grace: float = 0.3
@export var landing_hop_cooldown: float = 0.65
@export var max_altitude: float = 45.0
