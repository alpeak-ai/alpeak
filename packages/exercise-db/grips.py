"""Which way the palms face, for every exercise where the hands could go more than one way on
what they hold. The how-to says it in words (app/i18n_content.py `grip`), and the figure
turns its hands the same way (apps/web/src/figure/lift.ts; e2e/figure-3d.spec.ts checks they
agree). "over": thumbs towards each other on a bar; "under": thumbs pointing away from each
other. "palm" for one hand; "turn": the palms turn during the exercise."""

from __future__ import annotations

_BY_GRIP: dict[str, str] = {
    "mixed": """
        mixed_grip_chin
    """,
    "over_away": """
        overhead_press inverted_row pull_up lat_pulldown hanging_leg_raise
        anti_gravity_press band_assisted_pull_up barbell_shoulder_press bodyweight_mid_row
        bradford_rocky_presses close_grip_front_lat_pulldown
        full_range_of_motion_lat_pulldown hanging_pike heaving_snatch_balance
        kipping_muscle_up muscle_up overhead_squat power_jerk pullups push_press
        push_press_behind_the_neck rocky_pull_ups_pulldowns scapular_pull_up
        seated_barbell_military_press side_to_side_chins
        smith_machine_overhead_shoulder_press snatch_balance split_jerk
        standing_barbell_press_behind_neck standing_bradford_press standing_military_press
        standing_overhead_barbell_triceps_extension weighted_pull_ups wide_grip_lat_pulldown
        wide_grip_pulldown_behind_the_neck wide_grip_rear_pull_up
    """,
    "over_back": """
        barbell_hack_squat barbell_shrug_behind_the_back smith_machine_behind_the_back_shrug
        standing_palms_up_barbell_behind_the_back_wrist_curl
    """,
    "over_down": """
        triceps_pushdown ab_roller barbell_ab_rollout barbell_ab_rollout_on_knees
        barbell_rollout_from_bench cable_incline_pushdown front_cable_raise
        kneeling_high_pulley_row low_pulley_row_to_neck palms_down_wrist_curl_over_a_bench
        reverse_barbell_curl reverse_barbell_preacher_curls reverse_cable_curl
        seated_palms_down_barbell_wrist_curl straight_arm_pulldown
        triceps_pushdown_v_bar_attachment wrist_roller wrist_rotations_with_straight_bar
    """,
    "over_feet": """
        barbell_bench_press barbell_bench_press_medium_grip barbell_guillotine_bench_press
        barbell_incline_bench_press_medium_grip barbell_incline_shoulder_raise
        bench_press_powerlifting bench_press_with_bands bench_press_with_chains
        bent_arm_barbell_pullover board_press cable_incline_triceps_extension
        cable_lying_triceps_extension close_grip_barbell_bench_press close_grip_ez_bar_press
        decline_barbell_bench_press decline_close_grip_bench_to_skull_crusher
        decline_ez_bar_triceps_extension decline_smith_press ez_bar_skullcrusher floor_press
        floor_press_with_chains incline_barbell_triceps_extension incline_bench_pull
        jm_press lying_cambered_barbell_row
        lying_close_grip_barbell_triceps_extension_behind_the_head
        lying_close_grip_barbell_triceps_press_to_chin lying_triceps_press neck_press
        pin_presses reverse_band_bench_press smith_incline_shoulder_raise
        smith_machine_bench_press smith_machine_close_grip_bench_press
        smith_machine_decline_press smith_machine_incline_bench_press
        straight_bar_bench_mid_rows straight_raises_on_incline_bench
        wide_grip_barbell_bench_press wide_grip_decline_barbell_bench_press
        wide_grip_decline_barbell_pullover
    """,
    "over_legs": """
        romanian_deadlift conventional_deadlift barbell_row axle_deadlift barbell_deadlift
        barbell_rear_delt_row barbell_shrug bent_over_barbell_row cable_deadlifts
        cable_shrugs clean clean_deadlift clean_pull clean_shrug clean_and_jerk
        clean_and_press clean_from_blocks deadlift_with_bands deadlift_with_chains
        deficit_deadlift front_raise_and_pullover hang_clean hang_clean_below_the_knees
        hang_snatch hang_snatch_below_knees muscle_snatch power_clean
        power_clean_from_blocks power_snatch power_snatch_from_blocks rack_pull_with_bands
        rack_pulls reverse_band_deadlift reverse_band_sumo_deadlift
        romanian_deadlift_from_deficit smith_machine_bent_over_row
        smith_machine_hang_power_clean smith_machine_stiff_legged_deadlift
        smith_machine_upright_row snatch snatch_deadlift snatch_pull snatch_shrug
        snatch_from_blocks split_clean split_snatch standing_front_barbell_raise_over_head
        stiff_legged_barbell_deadlift sumo_deadlift sumo_deadlift_with_bands
        sumo_deadlift_with_chains upright_barbell_row upright_cable_row
        upright_row_with_bands wide_stance_stiff_legs
    """,
    "palm_down": """
        kneeling_single_arm_high_pulley_row palms_down_dumbbell_wrist_curl_over_a_bench
        seated_one_arm_dumbbell_palms_down_wrist_curl
    """,
    "palm_feet": """
        one_arm_dumbbell_bench_press one_arm_floor_press
        one_arm_pronated_dumbbell_triceps_extension
    """,
    "palm_forward": """
        dumbbell_one_arm_shoulder_press one_arm_lat_pulldown
    """,
    "palm_head": """
        one_arm_supinated_dumbbell_triceps_extension
    """,
    "palm_in": """
        one_arm_dumbbell_row one_arm_flat_bench_dumbbell_flye one_arm_side_deadlift
        seated_bent_over_one_arm_dumbbell_triceps_extension seated_one_arm_cable_pulley_rows
        single_arm_cable_crossover standing_bent_over_one_arm_dumbbell_triceps_extension
        standing_palm_in_one_arm_dumbbell_press
    """,
    "palm_legs": """
        dumbbell_one_arm_upright_row smith_machine_one_arm_upright_row
    """,
    "palm_side": """
        bent_over_low_pulley_side_lateral cable_seated_lateral_raise
        dumbbell_lying_one_arm_rear_lateral_raise lying_one_arm_lateral_raise
        one_arm_incline_lateral_raise one_arm_side_laterals
        standing_low_pulley_deltoid_raise
    """,
    "palm_up": """
        concentration_curls flexor_incline_dumbbell_curls one_arm_dumbbell_preacher_curl
        palms_up_dumbbell_wrist_curl_over_a_bench
        seated_one_arm_dumbbell_palms_up_wrist_curl standing_concentration_curl
        standing_one_arm_cable_curl standing_one_arm_dumbbell_curl_over_incline_bench
    """,
    "palm_you": """
        one_arm_chin_up
    """,
    "palms_curl": """
        dumbbell_curl alternate_incline_dumbbell_curl dumbbell_alternate_bicep_curl
        dumbbell_bicep_curl dumbbell_prone_incline_curl incline_dumbbell_curl
        incline_inner_biceps_curl lying_supine_dumbbell_curl seated_dumbbell_curl
        seated_dumbbell_inner_biceps_curl standing_inner_biceps_curl
    """,
    "palms_down": """
        seated_band_chest_press back_flyes_with_bands band_pull_apart cable_chest_press
        seated_dumbbell_palms_down_wrist_curl standing_cable_chest_press
        standing_dumbbell_reverse_curl
    """,
    "palms_feet": """
        dumbbell_bench_press decline_dumbbell_bench_press dumbbell_floor_press
        dumbbell_incline_shoulder_raise dumbbell_tricep_extension_pronated_grip
        incline_cable_chest_press incline_dumbbell_press tate_press
    """,
    "palms_forward": """
        dumbbell_shoulder_press alternating_cable_shoulder_press cable_shoulder_press
        seated_cable_shoulder_press seated_dumbbell_press
        see_saw_press_alternating_side_press shoulder_press_with_bands
        standing_alternating_dumbbell_press standing_dumbbell_press
    """,
    "palms_in": """
        chest_supported_db_row bent_over_two_dumbbell_row dumbbell_incline_row
        dumbbell_shrug middle_back_shrug trap_bar_deadlift tricep_dumbbell_kickback
    """,
    "palms_legs": """
        alternating_deltoid_raise dumbbell_clean dumbbell_raise front_dumbbell_raise
        front_incline_dumbbell_raise front_two_dumbbell_raise
        standing_dumbbell_straight_arm_front_delt_raise_above_head
        standing_dumbbell_upright_row stiff_legged_dumbbell_deadlift
    """,
    "palms_side": """
        lateral_raise lateral_raise_with_bands seated_side_lateral_raise side_lateral_raise
    """,
    "palms_together": """
        cable_fly seated_cable_row dual_pulley_row face_pull alternate_hammer_curl
        bent_over_dumbbell_rear_delt_raise_with_head_on_bench
        bent_over_two_dumbbell_row_with_palms_in cable_crossover
        cable_hammer_curls_rope_attachment cable_rear_delt_fly
        cable_rope_overhead_triceps_extension cable_rope_rear_delt_rows
        close_grip_dumbbell_press cross_body_hammer_curl decline_dumbbell_flyes
        decline_dumbbell_triceps_extension dumbbell_bench_press_with_neutral_grip
        dumbbell_flyes dumbbell_lying_rear_lateral_raise elevated_cable_rows
        flat_bench_cable_flyes hammer_curls hammer_grip_incline_db_bench_press
        incline_cable_flye incline_dumbbell_bench_with_palms_facing_in
        incline_dumbbell_flyes incline_hammer_curls inverted_row_with_straps iron_cross
        kneeling_cable_triceps_extension low_cable_crossover low_cable_triceps_extension
        lying_dumbbell_tricep_extension lying_rear_delt_raise preacher_hammer_dumbbell_curl
        reverse_flyes rope_straight_arm_pulldown seated_bent_over_rear_delt_raise
        seated_bent_over_two_arm_dumbbell_triceps_extension seated_cable_rows sled_row
        standing_bent_over_two_arm_dumbbell_triceps_extension
        standing_palms_in_dumbbell_press suspended_fallout suspended_row
        triceps_overhead_extension_with_rope triceps_pushdown_rope_attachment v_bar_pulldown
        v_bar_pullup
    """,
    "palms_up": """
        around_the_worlds high_cable_curls overhead_cable_curl
        seated_dumbbell_palms_up_wrist_curl two_arm_dumbbell_preacher_curl
    """,
    "turn_down": """
        zottman_curl
    """,
    "turn_down_one": """
        zottman_preacher_curl
    """,
    "turn_forward": """
        arnold_dumbbell_press
    """,
    "turn_forward_one": """
        kettlebell_arnold_press
    """,
    "turn_over": """
        dumbbell_lying_pronation
    """,
    "turn_together": """
        incline_dumbbell_flyes_with_a_twist
    """,
    "turn_up": """
        dumbbell_lying_supination shotgun_row
    """,
    "under_forward": """
        barbell_curl barbell_curls_lying_against_an_incline close_grip_ez_bar_curl_with_band
        close_grip_ez_bar_curl close_grip_standing_barbell_curl drag_curl ez_bar_curl
        lying_high_bench_barbell_curl reverse_grip_bent_over_rows spider_curl
        wide_grip_standing_barbell_curl
    """,
    "under_head": """
        reverse_triceps_bench_press
    """,
    "under_up": """
        cable_preacher_curl cable_wrist_curl finger_curls lying_cable_curl
        lying_close_grip_bar_curl_on_high_pulley palms_up_barbell_wrist_curl_over_a_bench
        preacher_curl reverse_grip_triceps_pushdown
        seated_close_grip_concentration_barbell_curl seated_palm_up_barbell_wrist_curl
        seated_two_arm_palms_up_low_pulley_wrist_curl standing_biceps_cable_curl
    """,
    "under_you": """
        chin_up gironda_sternum_chins gorilla_chin_crunch underhand_cable_pulldowns
    """,
}
# id -> grip
GRIPS: dict[str, str] = {ex: grip for grip, ids in _BY_GRIP.items() for ex in ids.split()}
