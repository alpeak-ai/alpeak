"""How-tos written for this project for the rest of the catalog (2026-11-30).

free-exercise-db's own instruction text was copied from Bodybuilding.com and is not free to
use (packages/exercise-db/README.md), so every exercise's steps are written here from
scratch: three short steps and one key cue, in plain words. Never paste, shorten or
translate another source's text into this file (AGENTS.md rule 10).
"""

from __future__ import annotations

# id -> (steps, cue)
HOW_TO_MORE: dict[str, tuple[list[str], str | None]] = {
    "3_4_sit_up": ([
        "Lie on your back with knees bent, feet flat and hands lightly behind your head.",
        "Curl your shoulders and upper back off the floor until you are about three quarters of the way up.",
        "Lower back down slowly without letting your head drop.",
    ], "Breathe out as you come up; don't pull on your neck."),
    "ab_crunch_machine": ([
        "Set the seat so the pads sit on your chest or shoulders and pick a light weight.",
        "Curl your chest down towards your hips by tightening your stomach.",
        "Come back up slowly until you feel the weight almost touch down.",
    ], "Move from your stomach, not by pulling with your arms."),
    "ab_roller": ([
        "Kneel on a mat holding the wheel under your shoulders.",
        "Roll out slowly, going only as far as your back stays flat.",
        "Pull it back towards your knees using your stomach.",
    ], "Stop before your lower back sags."),
    "advanced_kettlebell_windmill": ([
        "Press a kettlebell overhead with one arm, feet a little wider than your hips and turned slightly away from it.",
        "Keep your eyes on the kettlebell and push your hip out as you lower your free hand down your leg towards the floor.",
        "Stand back up the same way. Do all reps, then switch sides.",
    ], "Keep the top arm straight and locked the whole time."),
    "air_bike": ([
        "Lie on your back, hands behind your head, knees bent and feet off the floor.",
        "Bring one knee in as you twist the opposite elbow towards it while the other leg straightens.",
        "Switch sides in a smooth pedalling motion.",
    ], "Go slowly enough to feel each twist."),
    "alternate_hammer_curl": ([
        "Stand holding a dumbbell in each hand at your sides, palms facing in.",
        "Curl one dumbbell up to your shoulder, keeping the palm facing in.",
        "Lower it slowly, then curl the other arm.",
    ], "Keep your elbows by your sides."),
    "alternate_heel_touchers": ([
        "Lie on your back, knees bent, feet flat and arms by your sides.",
        "Lift your shoulders slightly and reach one hand towards the heel on the same side.",
        "Come back to the middle and reach to the other side.",
    ], "Keep your shoulders off the floor the whole set."),
    "alternate_incline_dumbbell_curl": ([
        "Sit back on a bench set to an incline, a dumbbell in each hand hanging down, palms forward.",
        "Curl one dumbbell up towards your shoulder without moving your upper arm.",
        "Lower it all the way, then curl the other one.",
    ], "Let your arm straighten fully at the bottom."),
    "alternate_leg_diagonal_bound": ([
        "Stand on one leg, slightly bent.",
        "Jump forward and out to the side, landing on the other foot.",
        "Jump straight back the other way and keep going, leg to leg.",
    ], "Land softly with a bent knee."),
    "alternating_cable_shoulder_press": ([
        "Stand or sit between two low cables holding a handle in each hand at shoulder height.",
        "Press one handle straight up overhead.",
        "Lower it back to your shoulder, then press the other one.",
    ], "Keep your ribs down and don't lean back."),
    "alternating_deltoid_raise": ([
        "Stand holding a dumbbell in each hand at your sides.",
        "Raise one arm out in front of you to shoulder height with a slight bend in the elbow.",
        "Lower it slowly and raise the other arm.",
    ], "Stop at shoulder height; no swinging."),
    "alternating_floor_press": ([
        "Lie on the floor with knees bent, a kettlebell in each hand above your chest.",
        "Lower one kettlebell until your upper arm touches the floor.",
        "Press it back up, then lower the other one.",
    ], "Keep your wrists straight."),
    "alternating_hang_clean": ([
        "Stand holding a kettlebell in each hand between your legs, knees slightly bent.",
        "Push your hips forward to drive one kettlebell up, letting it roll onto the back of your forearm at your shoulder.",
        "Lower it back between your legs, then clean the other one.",
    ], "The power comes from your hips, not your arm."),
    "alternating_kettlebell_press": ([
        "Stand holding a kettlebell at each shoulder.",
        "Press one kettlebell straight overhead until your arm is straight.",
        "Lower it back to your shoulder, then press the other.",
    ], "Squeeze your glutes so you don't lean back."),
    "alternating_kettlebell_row": ([
        "Hinge forward at the hips with a flat back, a kettlebell in each hand hanging below your shoulders.",
        "Row one kettlebell up to your ribs.",
        "Lower it slowly, then row the other one.",
    ], "Keep your back flat and still."),
    "alternating_renegade_row": ([
        "Get into a push-up position holding a kettlebell in each hand, feet a little wide.",
        "Row one kettlebell up to your ribs while keeping your hips square to the floor.",
        "Put it down and row the other one.",
    ], "Don't let your hips twist."),
    "anti_gravity_press": ([
        "Lie face down on an incline bench holding a barbell below you with an overhand grip.",
        "Lift the bar up and forward until your arms point straight out past your head.",
        "Lower it back under control.",
    ], "Keep the weight light; this is for your upper back and shoulders."),
    "arnold_dumbbell_press": ([
        "Sit holding two dumbbells in front of your shoulders, palms facing you.",
        "Press them overhead while turning your palms to face forward.",
        "Lower them back, turning your palms towards you again.",
    ], "Keep your back against the bench."),
    "around_the_worlds": ([
        "Lie on a bench holding a light dumbbell in each hand at your hips, palms up.",
        "Sweep your arms out to the sides and over your head in a wide arc, arms almost straight.",
        "Sweep them back down the same way to your hips.",
    ], "Use light weights and move slowly."),
    "atlas_stone_trainer": ([
        "Stand over the stone with feet a little wide and wrap your arms around it.",
        "Lift it up onto your lap by pushing your hips back and then up.",
        "Stand up tall with the stone, then put it down with control.",
    ], "Keep the stone close to your body."),
    "atlas_stones": ([
        "Stand over the stone, bend down and wrap your arms around it.",
        "Lift it onto your lap, then drive your hips forward to roll it up onto your chest.",
        "Stand tall and load it onto the platform, then reset.",
    ], "Keep the stone tight against you all the way."),
    "axle_deadlift": ([
        "Stand with the thick bar over the middle of your feet and grip it just outside your legs.",
        "Bend your knees until your shins touch the bar, chest up and back flat.",
        "Push the floor away to stand up, then lower it the same way.",
    ], "Keep the bar close to your legs."),
    "back_flyes_with_bands": ([
        "Hold a band in front of you at chest height, arms straight, hands shoulder width apart.",
        "Pull your hands out to your sides by squeezing your shoulder blades together.",
        "Return slowly.",
    ], "Keep your arms straight and shoulders down."),
    "backward_drag": ([
        "Attach a sled to a harness or hold its straps, facing the sled.",
        "Walk backwards in small steps, staying low with your knees bent.",
        "Keep going for the distance or time set.",
    ], "Push through the balls of your feet."),
    "backward_medicine_ball_throw": ([
        "Stand holding a medicine ball in front of you, feet shoulder width.",
        "Squat down a little, then jump up and throw the ball back over your head.",
        "Pick up the ball and reset before the next throw.",
    ], "Throw with your legs and hips, not just your arms."),
    "balance_board": ([
        "Stand on the board with feet hip width apart, near something you can hold.",
        "Find your balance and hold the board level.",
        "Hold for the time set, staying relaxed.",
    ], "Keep your knees soft."),
    "ball_leg_curl": ([
        "Lie on your back with your heels on an exercise ball and your arms flat on the floor.",
        "Lift your hips, then pull the ball towards you by bending your knees.",
        "Roll it back out slowly, keeping your hips up.",
    ], "Keep your hips high the whole time."),
    "band_assisted_pull_up": ([
        "Loop a band around the pull-up bar and put one knee or foot in it.",
        "Hang with straight arms, then pull your chest up towards the bar.",
        "Lower yourself slowly to straight arms.",
    ], "Use a lighter band as you get stronger."),
    "band_good_morning": ([
        "Stand on a band and loop the other end behind your neck, onto your upper back.",
        "Push your hips back with soft knees and lean forward with a flat back.",
        "Squeeze your glutes to stand back up.",
    ], "Keep your back flat; the movement is at the hips."),
    "band_good_morning_pull_through": ([
        "Anchor a band low behind you and stand facing away holding it between your legs.",
        "Push your hips back and let the band pull your hands back between your legs.",
        "Drive your hips forward to stand tall.",
    ], "Squeeze your glutes at the top."),
    "band_hip_adductions": ([
        "Anchor a band low to the side and loop it around the ankle nearest the anchor.",
        "Pull that leg in across your body against the band.",
        "Let it back out slowly. Do all reps, then switch sides.",
    ], "Stand tall; hold something for balance if you need to."),
    "band_pull_apart": ([
        "Hold a band in front of you at shoulder height, arms straight.",
        "Pull the band apart until it touches your chest.",
        "Return slowly.",
    ], "Squeeze your shoulder blades together."),
    "band_skull_crusher": ([
        "Lie on your back with a band anchored behind your head, holding it with your arms pointing up.",
        "Bend your elbows to bring your hands towards your forehead.",
        "Straighten your arms back up.",
    ], "Keep your upper arms still."),
    "barbell_ab_rollout": ([
        "Kneel or stand behind a loaded barbell, hands on the bar under your shoulders.",
        "Roll the bar forward as far as you can keep your back flat.",
        "Pull it back using your stomach.",
    ], "Stop before your lower back sags."),
    "barbell_ab_rollout_on_knees": ([
        "Kneel on a mat holding a loaded barbell under your shoulders.",
        "Roll the bar forward, letting your hips follow, as far as you can keep your back flat.",
        "Pull it back towards your knees.",
    ], "Keep your stomach tight the whole way."),
    "barbell_bench_press_medium_grip": ([
        "Lie on the bench, eyes under the bar, hands a little wider than your shoulders.",
        "Lower the bar to the middle of your chest, elbows slightly tucked.",
        "Press it back up until your arms are straight.",
    ], "Keep your feet flat and your shoulder blades pulled back."),
    "barbell_curl": ([
        "Stand holding a barbell at your thighs, palms forward, hands shoulder width.",
        "Curl the bar up to your shoulders without moving your elbows.",
        "Lower it slowly to straight arms.",
    ], "Don't swing your back."),
    "barbell_curls_lying_against_an_incline": ([
        "Lie face down on an incline bench, holding a barbell with your arms hanging straight down, palms forward.",
        "Curl the bar up towards your shoulders.",
        "Lower it slowly.",
    ], "Keep your upper arms pointing at the floor."),
    "barbell_deadlift": ([
        "Stand with the bar over the middle of your feet and grip it just outside your legs.",
        "Bend your knees until your shins touch the bar, chest up, back flat.",
        "Push the floor away and stand up with the bar close to your legs, then lower it the same way.",
    ], "Keep your back flat from start to finish."),
    "barbell_full_squat": ([
        "Set the bar on your upper back, hands just outside your shoulders, feet about shoulder width.",
        "Sit down between your heels as low as you can with a flat back.",
        "Drive through your whole foot to stand back up.",
    ], "Keep your chest up and knees following your toes."),
    "barbell_glute_bridge": ([
        "Sit on the floor with a padded barbell over your hips, knees bent and feet flat.",
        "Push through your heels to lift your hips until your body is straight from knees to shoulders.",
        "Lower slowly.",
    ], "Squeeze your glutes at the top."),
    "barbell_guillotine_bench_press": ([
        "Lie on a bench with a wide grip on the bar.",
        "Lower the bar slowly towards your upper chest and neck area, elbows out.",
        "Press it back up.",
    ], "Use a light weight and a spotter; this one is risky."),
    "barbell_hack_squat": ([
        "Stand in front of a barbell placed behind your heels and grip it behind your legs.",
        "Stand up with the bar behind you, chest up and back flat.",
        "Squat back down until the bar is near the floor, then stand up again.",
    ], "Keep the bar close to the backs of your legs."),
    "barbell_incline_bench_press_medium_grip": ([
        "Lie on an incline bench, hands a little wider than your shoulders.",
        "Lower the bar to your upper chest.",
        "Press it back up to straight arms.",
    ], "Keep your shoulder blades pulled back."),
    "barbell_incline_shoulder_raise": ([
        "Lie on an incline bench holding a barbell above your chest with straight arms.",
        "Push the bar higher by reaching your shoulders forward off the bench.",
        "Let your shoulders sink back down.",
    ], "Keep your elbows straight; only the shoulders move."),
    "barbell_lunge": ([
        "Set a barbell on your upper back and stand tall.",
        "Step forward and lower until both knees are bent at about a right angle.",
        "Push back to the start. Alternate legs or do all reps on one side, then switch.",
    ], "Keep your front knee over your foot."),
    "barbell_rear_delt_row": ([
        "Hinge forward with a flat back, holding a barbell with a wide overhand grip.",
        "Row the bar to your upper chest, elbows pointing out.",
        "Lower it slowly.",
    ], "Pull with the back of your shoulders, not your arms."),
    "barbell_rollout_from_bench": ([
        "Kneel on a bench holding a barbell on the floor in front of it.",
        "Roll the bar forward as far as you can keep your back flat.",
        "Pull it back towards the bench.",
    ], "Keep your stomach tight."),
    "barbell_seated_calf_raise": ([
        "Sit on a bench with the balls of your feet on a plate and a padded barbell across your thighs.",
        "Raise your heels as high as you can.",
        "Lower them slowly below the plate.",
    ], "Pause at the top."),
    "barbell_shoulder_press": ([
        "Stand holding the bar at your collarbone, hands just outside your shoulders.",
        "Press it straight overhead until your arms are straight.",
        "Lower it back to your collarbone.",
    ], "Squeeze your glutes so you don't lean back."),
    "barbell_shrug": ([
        "Stand holding a barbell at your thighs, hands shoulder width.",
        "Lift your shoulders straight up towards your ears.",
        "Lower them slowly.",
    ], "Don't roll your shoulders; straight up and down."),
    "barbell_shrug_behind_the_back": ([
        "Stand holding a barbell behind your thighs, palms facing back.",
        "Lift your shoulders straight up towards your ears.",
        "Lower them slowly.",
    ], "Keep your arms straight."),
    "barbell_side_bend": ([
        "Stand with a barbell on your upper back, feet hip width apart.",
        "Bend slowly to one side as far as is comfortable.",
        "Come back up and bend to the other side.",
    ], "Bend straight sideways, not forwards."),
    "barbell_side_split_squat": ([
        "Set a barbell on your upper back and stand with your feet wide.",
        "Bend one knee and sit to that side, keeping the other leg straight.",
        "Push back up. Do all reps, then switch sides.",
    ], "Keep your chest up."),
    "barbell_squat": ([
        "Set the bar on your upper back, hands just outside your shoulders, feet about shoulder width.",
        "Sit down between your heels until your thighs are at least level.",
        "Drive through your whole foot to stand back up.",
    ], "Keep your chest up and your back flat."),
    "barbell_squat_to_a_bench": ([
        "Set the bar on your upper back and stand in front of a bench.",
        "Sit back until you just touch the bench.",
        "Stand straight back up without resting.",
    ], "Control the way down."),
    "barbell_step_ups": ([
        "Set a barbell on your upper back and stand facing a box or bench.",
        "Step up with one foot and stand tall on top.",
        "Step down with control. Alternate legs or do all reps on one side, then switch.",
    ], "Push through the foot on the box."),
    "barbell_walking_lunge": ([
        "Set a barbell on your upper back and stand tall.",
        "Step forward and lower until both knees are bent at about a right angle.",
        "Bring the back foot through into the next step and keep walking.",
    ], "Keep your chest up."),
    "battling_ropes": ([
        "Hold one rope end in each hand, feet shoulder width, knees bent.",
        "Whip the ropes up and down quickly to make waves.",
        "Keep going for the time set.",
    ], "Stay low and keep your back flat."),
    "bear_crawl_sled_drags": ([
        "Attach the sled to a harness and get on your hands and feet, facing away from it.",
        "Crawl forward, moving opposite hand and foot together.",
        "Keep going for the distance set.",
    ], "Keep your hips low."),
    "bench_dips": ([
        "Sit on the edge of a bench, hands next to your hips, and slide your hips off.",
        "Bend your elbows to lower your hips towards the floor.",
        "Push back up to straight arms.",
    ], "Keep your back close to the bench."),
    "bench_jump": ([
        "Stand next to a bench with feet together.",
        "Jump sideways over the bench and land softly.",
        "Jump straight back and keep going.",
    ], "Land on the balls of your feet with bent knees."),
    "bench_press_powerlifting": ([
        "Lie on the bench, arch your upper back and plant your feet.",
        "Lower the bar to your lower chest, elbows tucked.",
        "Press it back up until your arms are straight.",
    ], "Keep your shoulder blades squeezed together."),
    "bench_press_with_bands": ([
        "Set up for a normal bench press with bands attached to each end of the bar.",
        "Lower the bar to your chest under control.",
        "Press it back up; it gets harder near the top.",
    ], "Push fast off your chest."),
    "bench_press_with_chains": ([
        "Set up for a normal bench press with chains hanging from each end of the bar.",
        "Lower the bar to your chest under control.",
        "Press it back up; it gets harder as the chains lift.",
    ], "Keep your shoulder blades pulled back."),
    "bench_sprint": ([
        "Stand facing a low bench or step.",
        "Tap one foot on top, then quickly swap feet like running in place.",
        "Keep going for the time set.",
    ], "Stay on the balls of your feet."),
    "bent_arm_barbell_pullover": ([
        "Lie across a bench holding a barbell above your chest, elbows slightly bent.",
        "Lower the bar back over your head in an arc until you feel a stretch.",
        "Pull it back over your chest.",
    ], "Keep the elbow bend the same throughout."),
    "bent_arm_dumbbell_pullover": ([
        "Lie on a bench holding one dumbbell with both hands above your chest.",
        "Lower it back over your head in an arc, elbows slightly bent.",
        "Pull it back over your chest.",
    ], "Keep your hips down."),
    "bent_knee_hip_raise": ([
        "Lie on your back with knees bent and feet off the floor.",
        "Lift your hips off the floor, bringing your knees towards your chest.",
        "Lower slowly.",
    ], "Move slowly, no swinging."),
    "bent_over_barbell_row": ([
        "Hinge forward with a flat back, holding a barbell just below your knees.",
        "Row the bar to your lower ribs.",
        "Lower it slowly to straight arms.",
    ], "Keep your back flat and still."),
    "bent_over_dumbbell_rear_delt_raise_with_head_on_bench": ([
        "Stand bent over with your forehead resting on an incline bench, a dumbbell in each hand.",
        "Raise the dumbbells out to your sides, elbows slightly bent.",
        "Lower them slowly.",
    ], "Lift with the back of your shoulders."),
    "bent_over_low_pulley_side_lateral": ([
        "Stand side-on to a low cable and hinge forward, holding the handle with the far hand.",
        "Raise your arm out to the side until it is level with your shoulder.",
        "Lower it slowly. Do all reps, then switch sides.",
    ], "Keep a slight bend in your elbow."),
    "bent_over_one_arm_long_bar_row": ([
        "Stand over a barbell with one end anchored, holding the free end with one hand.",
        "Hinge forward with a flat back and row the bar to your ribs.",
        "Lower it slowly. Do all reps, then switch sides.",
    ], "Keep your back flat."),
    "bent_over_two_arm_long_bar_row": ([
        "Straddle a barbell with one end anchored, gripping just behind the plates with both hands.",
        "Hinge forward with a flat back and row the bar to your chest.",
        "Lower it slowly.",
    ], "Squeeze your shoulder blades together at the top."),
    "bent_over_two_dumbbell_row": ([
        "Hinge forward with a flat back, a dumbbell in each hand.",
        "Row both dumbbells to your ribs.",
        "Lower them slowly.",
    ], "Keep your back flat and still."),
    "bent_over_two_dumbbell_row_with_palms_in": ([
        "Hold a dumbbell in each hand, palms in, and lean forward from the hips with a flat back.",
        "Row both dumbbells to your ribs, elbows close.",
        "Lower them slowly.",
    ], "Squeeze your shoulder blades together."),
    "bent_press": ([
        "Hold a kettlebell at one shoulder, feet a little wide.",
        "Lean your body away and under the kettlebell until your arm is straight above you.",
        "Stand back up with the arm locked, then lower it. Switch sides.",
    ], "Keep your eyes on the kettlebell. Advanced: start light."),
    "board_press": ([
        "Lie on the bench with a board on your chest, held by a partner or strapped on.",
        "Lower the bar until it touches the board.",
        "Press it back up.",
    ], "Keep your shoulder blades pulled back."),
    "body_tricep_press": ([
        "Kneel or stand in front of a bench, forearms on it and body straight.",
        "Push down to straighten your arms, lifting your body.",
        "Lower back to your forearms slowly.",
    ], "Keep your body straight."),
    "body_up": ([
        "Start in a forearm plank.",
        "Push up onto your hands one arm at a time.",
        "Lower back down to your forearms and repeat.",
    ], "Keep your hips still."),
    "bodyweight_flyes": ([
        "Set two bars low in a rack and get into a push-up position holding them.",
        "Let your arms spread apart slowly, lowering your chest.",
        "Pull your arms back together.",
    ], "Keep a slight bend in your elbows."),
    "bodyweight_mid_row": ([
        "Lie under a low bar, holding it with straight arms and your body straight.",
        "Pull your chest up to the bar.",
        "Lower yourself slowly.",
    ], "Keep your body in one line."),
    "bodyweight_squat": ([
        "Stand with feet about shoulder width.",
        "Sit down between your heels as low as is comfortable.",
        "Push through your whole foot to stand.",
    ], "Keep your chest up and heels down."),
    "bodyweight_walking_lunge": ([
        "Stand tall with your hands on your hips.",
        "Step forward and lower until both knees are bent at about a right angle.",
        "Bring the back foot through into the next step and keep walking.",
    ], "Keep your front knee over your foot."),
    "bosu_ball_cable_crunch_with_side_bends": ([
        "Sit on a balance ball with a cable handle held at your head.",
        "Crunch forward and bend to one side.",
        "Come back up and crunch to the other side.",
    ], "Move slowly from your stomach."),
    "bottoms_up": ([
        "Lie on your back with your legs straight up.",
        "Lift your hips off the floor, pushing your feet towards the ceiling.",
        "Lower slowly.",
    ], "Use your stomach, not momentum."),
    "bottoms_up_clean_from_the_hang_position": ([
        "Hold a kettlebell by the handle between your legs.",
        "Drive your hips forward and pull it up so it ends upside down at your shoulder, bottom up.",
        "Lower it back down. Do all reps, then switch sides.",
    ], "Squeeze the handle hard to keep it balanced."),
    "box_jump_multiple_response": ([
        "Stand facing a box.",
        "Jump onto the box, land softly, then step or hop down.",
        "Jump again straight away and keep going.",
    ], "Land with soft knees."),
    "box_skip": ([
        "Stand facing a low box.",
        "Skip up onto the box, driving one knee high.",
        "Land softly and skip down, then switch legs.",
    ], "Stay light on your feet."),
    "box_squat": ([
        "Set the bar on your upper back and stand in front of a box.",
        "Sit back until you are seated on the box.",
        "Stand straight back up.",
    ], "Keep your shins as upright as you can."),
    "box_squat_with_bands": ([
        "Set up a box squat with bands attached to the bar and anchored low.",
        "Sit back until you are seated on the box.",
        "Stand up fast; it gets harder near the top.",
    ], "Keep your chest up."),
    "box_squat_with_chains": ([
        "Set up a box squat with chains hanging from each end of the bar.",
        "Sit back until you are seated on the box.",
        "Stand up fast as the chains lift off the floor.",
    ], "Keep your back flat."),
    "bradford_rocky_presses": ([
        "Stand holding a barbell at your collarbone, hands just outside your shoulders.",
        "Press it just over your head and lower it behind your neck.",
        "Press it back over your head and lower it to the front. Keep going.",
    ], "Use a light weight; only press as high as clears your head."),
    "butt_lift_bridge": ([
        "Lie on your back with knees bent and feet flat near your hips.",
        "Push through your heels to lift your hips until your body is straight from knees to shoulders.",
        "Lower slowly.",
    ], "Squeeze your glutes at the top."),
    "butt_ups": ([
        "Get into a forearm plank.",
        "Lift your hips up high towards the ceiling.",
        "Lower back down to a straight plank.",
    ], "Keep your stomach tight."),
    "butterfly": ([
        "Sit in the machine with your back flat and hold the handles or pads at chest height.",
        "Bring your arms together in front of your chest.",
        "Let them open slowly until you feel a stretch.",
    ], "Keep a slight bend in your elbows."),
    "cable_chest_press": ([
        "Stand between two cables set at chest height, a handle in each hand, one foot forward.",
        "Press the handles straight out in front of your chest.",
        "Bring them back slowly.",
    ], "Keep your shoulders down."),
    "cable_crossover": ([
        "Stand between two high cables, a handle in each hand, leaning slightly forward.",
        "Pull your hands down and together in front of your hips.",
        "Let them back up and out slowly.",
    ], "Keep a slight bend in your elbows."),
    "cable_deadlifts": ([
        "Stand facing a low cable with a bar attachment, feet hip width.",
        "Push your hips back and bend your knees to grab the bar, back flat.",
        "Stand up tall, then lower it the same way.",
    ], "Keep your back flat."),
    "cable_hammer_curls_rope_attachment": ([
        "Stand facing a low cable holding a rope, palms facing each other.",
        "Curl the rope up to your shoulders.",
        "Lower it slowly.",
    ], "Keep your elbows by your sides."),
    "cable_hip_adduction": ([
        "Stand side-on to a low cable with the strap on the ankle nearest it.",
        "Pull that leg in across the front of your other leg.",
        "Let it back out slowly. Do all reps, then switch sides.",
    ], "Stand tall and hold on for balance."),
    "cable_incline_pushdown": ([
        "Lie on an incline bench facing away from a high cable, holding a bar overhead.",
        "Push the bar down towards your thighs with straight arms.",
        "Let it back up slowly.",
    ], "Keep your arms straight."),
    "cable_incline_triceps_extension": ([
        "Lie on an incline bench with your head towards a low cable, holding a bar above you.",
        "Bend your elbows to lower the bar behind your head.",
        "Straighten your arms back up.",
    ], "Keep your upper arms still."),
    "cable_internal_rotation": ([
        "Stand side-on to a cable at elbow height, holding it with the near hand, elbow bent at your side.",
        "Rotate your forearm in across your stomach.",
        "Let it back out slowly. Do all reps, then switch sides.",
    ], "Keep your elbow tucked against your side."),
    "cable_iron_cross": ([
        "Stand between two high cables holding a handle in each hand, arms out to the sides.",
        "Pull your arms down and in to your sides in a wide arc.",
        "Let them back up slowly.",
    ], "Keep a slight bend in your elbows."),
    "cable_judo_flip": ([
        "Kneel side-on to a high cable holding a rope with both hands over one shoulder.",
        "Pull it down and across your body, turning your shoulders.",
        "Let it back up slowly. Do all reps, then switch sides.",
    ], "Turn from your waist, arms stay firm."),
    "cable_lying_triceps_extension": ([
        "Lie on a bench with your head towards a low cable, holding a bar above your chest.",
        "Bend your elbows to bring the bar towards your forehead.",
        "Straighten your arms back up.",
    ], "Keep your upper arms still."),
    "cable_one_arm_tricep_extension": ([
        "Stand facing a high cable holding a handle in one hand, elbow by your side.",
        "Push the handle down until your arm is straight.",
        "Let it back up slowly. Do all reps, then switch arms.",
    ], "Only your forearm moves."),
    "cable_preacher_curl": ([
        "Sit at a preacher bench in front of a low cable, upper arms on the pad, holding a bar.",
        "Curl the bar up towards your shoulders.",
        "Lower it slowly to straight arms.",
    ], "Keep your upper arms on the pad."),
    "cable_rear_delt_fly": ([
        "Stand between two high cables, holding the left cable in your right hand and the right in your left.",
        "Pull your arms out and back to the sides.",
        "Return slowly.",
    ], "Squeeze your shoulder blades together."),
    "cable_reverse_crunch": ([
        "Lie on your back with your feet towards a low cable, strap on your ankles.",
        "Bring your knees towards your chest and lift your hips.",
        "Lower slowly.",
    ], "Move slowly from your stomach."),
    "cable_rope_overhead_triceps_extension": ([
        "Face away from a cable holding a rope behind your head, elbows bent.",
        "Straighten your arms forward and up.",
        "Bend your elbows to bring it back slowly.",
    ], "Keep your elbows pointing forward."),
    "cable_rope_rear_delt_rows": ([
        "Stand facing a cable at chest height holding a rope.",
        "Pull the rope towards your face, elbows high and wide.",
        "Return slowly.",
    ], "Squeeze the back of your shoulders."),
    "cable_russian_twists": ([
        "Sit on a bench side-on to a cable at chest height, holding the handle with both hands.",
        "Turn your shoulders away from the cable with straight arms.",
        "Come back slowly. Do all reps, then switch sides.",
    ], "Turn from your waist."),
    "cable_seated_crunch": ([
        "Sit facing away from a high cable holding a rope by your head.",
        "Curl your chest down towards your hips.",
        "Come back up slowly.",
    ], "Move from your stomach, not your arms."),
    "cable_seated_lateral_raise": ([
        "Sit side-on to a low cable holding the handle with the far hand.",
        "Raise your arm out to the side to shoulder height.",
        "Lower it slowly. Do all reps, then switch sides.",
    ], "Keep a slight bend in your elbow."),
    "cable_shoulder_press": ([
        "Sit or stand between two low cables, handles at shoulder height.",
        "Press both handles overhead.",
        "Lower them back to your shoulders.",
    ], "Keep your ribs down."),
    "cable_shrugs": ([
        "Stand facing a low cable holding a bar at your thighs.",
        "Lift your shoulders straight up towards your ears.",
        "Lower them slowly.",
    ], "Keep your arms straight."),
    "cable_wrist_curl": ([
        "Sit with your forearms on your thighs and your hands past your knees, holding a low cable bar, palms up.",
        "Curl your wrists up.",
        "Lower them slowly.",
    ], "Only your wrists move."),
    "calf_machine_shoulder_shrug": ([
        "Stand in a standing calf machine with the pads on your shoulders.",
        "Lift your shoulders straight up towards your ears.",
        "Lower them slowly.",
    ], "Keep your legs straight and still."),
    "calf_press": ([
        "Sit in the calf machine with the balls of your feet on the platform.",
        "Push your toes down to raise the weight as far as you can.",
        "Let your heels back slowly.",
    ], "Pause at the top."),
    "calf_press_on_the_leg_press_machine": ([
        "Sit in the leg press with the balls of your feet on the bottom of the platform, legs straight.",
        "Push the platform away with your toes.",
        "Let it back slowly.",
    ], "Keep your knees straight but not locked."),
    "calf_raise_on_a_dumbbell": ([
        "Stand with the balls of one foot on a dumbbell handle, holding onto something.",
        "Raise your heel as high as you can.",
        "Lower it slowly. Do all reps, then switch feet.",
    ], "Go slowly; balance is part of it."),
    "calf_raises_with_bands": ([
        "Stand on a band, holding the ends at your shoulders.",
        "Rise up onto your toes.",
        "Lower slowly.",
    ], "Pause at the top."),
    "car_deadlift": ([
        "Stand in the frame with handles at your sides.",
        "Bend your knees and grab the handles, back flat.",
        "Stand up tall, then lower with control.",
    ], "Keep your back flat."),
    "car_drivers": ([
        "Stand holding a weight plate in front of you with straight arms.",
        "Turn the plate like a steering wheel to one side.",
        "Turn it the other way and keep going.",
    ], "Keep your arms at shoulder height."),
    "carioca_quick_step": ([
        "Stand side-on, feet hip width.",
        "Step sideways, crossing one foot in front, then behind the other.",
        "Move quickly for the distance set, then go back the other way.",
    ], "Turn from your hips and stay light on your feet."),
    "catch_and_overhead_throw": ([
        "Stand facing a partner or wall holding a medicine ball.",
        "Raise the ball over your head and throw it hard.",
        "Catch it and repeat.",
    ], "Throw with your whole body."),
    "chain_handle_extension": ([
        "Kneel or stand holding a chain handle behind your head.",
        "Straighten your arms overhead.",
        "Lower slowly.",
    ], "Keep your elbows pointing up."),
    "chain_press": ([
        "Lie on a bench holding chain handles at your chest.",
        "Press them up until your arms are straight.",
        "Lower slowly.",
    ], "Keep your shoulder blades pulled back."),
    "chair_squat": ([
        "Sit in the squat machine with the pads on your shoulders.",
        "Squat down as low as is comfortable.",
        "Push back up to standing.",
    ], "Keep your back against the pad."),
    "chest_push_from_3_point_stance": ([
        "Get into a low three-point stance holding a medicine ball in one hand at your chest.",
        "Drive forward and push the ball out hard with both hands.",
        "Run after it, then reset.",
    ], "Explode forward from your legs."),
    "chest_push_multiple_response": ([
        "Kneel holding a medicine ball at your chest.",
        "Push the ball forward hard, falling forward onto your hands.",
        "Push yourself back up and repeat.",
    ], "Push with your whole body."),
    "chest_push_single_response": ([
        "Kneel holding a medicine ball at your chest.",
        "Push the ball forward hard and let yourself fall forward onto your hands.",
        "Reset and repeat.",
    ], "Throw as far as you can."),
    "chest_push_with_run_release": ([
        "Stand holding a medicine ball at your chest.",
        "Start running forward and push the ball out hard after a few steps.",
        "Pick it up and reset.",
    ], "Push as you step."),
    "chin_up": ([
        "Hang from a bar with hands shoulder width, palms facing you.",
        "Pull your chin up over the bar.",
        "Lower yourself slowly to straight arms.",
    ], "Keep your shoulders down, away from your ears."),
    "circus_bell": ([
        "Stand over the bell and pull it to your shoulder.",
        "Press it overhead until your arm is straight.",
        "Lower it with control.",
    ], "Keep your stomach tight."),
    "clean": ([
        "Stand with the bar over your feet, grip just outside your legs.",
        "Pull it up fast, then drop under it to catch it on your shoulders in a squat.",
        "Stand up tall.",
    ], "Keep the bar close. Learn it with a coach."),
    "clean_and_jerk": ([
        "Clean the bar to your shoulders.",
        "Dip your knees and drive the bar overhead, splitting your feet.",
        "Bring your feet together, then lower the bar.",
    ], "Learn it with a coach."),
    "clean_and_press": ([
        "Clean the bar to your shoulders.",
        "Press it straight overhead.",
        "Lower it to your shoulders, then to the floor.",
    ], "Keep your stomach tight."),
    "clean_deadlift": ([
        "Set up like a clean, hips a little lower, chest up.",
        "Lift the bar to standing, keeping it close to your legs.",
        "Lower it the same way.",
    ], "Keep your back flat."),
    "clean_from_blocks": ([
        "Set the bar on blocks at knee height and grip it.",
        "Pull it up fast and catch it on your shoulders.",
        "Stand tall, then put it back on the blocks.",
    ], "Keep the bar close."),
    "clean_pull": ([
        "Set up like a clean.",
        "Pull the bar up fast, finishing tall on your toes with your shoulders up.",
        "Lower it back down.",
    ], "Extend your hips fully."),
    "clean_shrug": ([
        "Stand holding the bar at your thighs with a clean grip.",
        "Shrug your shoulders up fast while rising onto your toes.",
        "Lower back down.",
    ], "Keep your arms straight."),
    "clock_push_up": ([
        "Get into a push-up position.",
        "Do a push-up, then walk your hands a step to one side.",
        "Keep going around in a circle, then switch direction.",
    ], "Keep your body in one line."),
    "close_grip_barbell_bench_press": ([
        "Lie on the bench with hands shoulder width apart on the bar.",
        "Lower the bar to your lower chest, elbows close.",
        "Press it back up.",
    ], "Keep your elbows tucked."),
    "close_grip_dumbbell_press": ([
        "Lie on a bench holding two dumbbells together above your chest.",
        "Lower them to your chest, keeping them touching.",
        "Press them back up.",
    ], "Squeeze the dumbbells together."),
    "close_grip_ez_bar_curl": ([
        "Stand holding an EZ bar with a close grip.",
        "Curl it up to your shoulders.",
        "Lower it slowly.",
    ], "Don't swing."),
    "close_grip_ez_bar_curl_with_band": ([
        "Stand on a band attached to an EZ bar, hands close together.",
        "Curl the bar up to your shoulders.",
        "Lower it slowly.",
    ], "Keep your elbows by your sides."),
    "close_grip_ez_bar_press": ([
        "Lie on a bench holding an EZ bar with a close grip.",
        "Lower it to your lower chest, elbows tucked.",
        "Press it back up.",
    ], "Keep your elbows close."),
    "close_grip_front_lat_pulldown": ([
        "Sit at a pulldown with a close grip on the bar.",
        "Pull it down to your upper chest.",
        "Let it back up slowly.",
    ], "Pull your elbows down towards your ribs."),
    "close_grip_push_up_off_of_a_dumbbell": ([
        "Get into a push-up position with both hands on a dumbbell standing upright.",
        "Lower your chest to the dumbbell.",
        "Push back up.",
    ], "Keep your elbows close."),
    "close_grip_standing_barbell_curl": ([
        "Stand holding a barbell with hands close together.",
        "Curl it up to your shoulders.",
        "Lower it slowly.",
    ], "Keep your elbows still."),
    "cocoons": ([
        "Lie on your back with arms and legs straight.",
        "Bring your knees to your chest as you lift your upper body and wrap your arms around your knees.",
        "Lower back down slowly.",
    ], "Move slowly."),
    "conan_s_wheel": ([
        "Hold the bar on your chest.",
        "Walk forward in a circle.",
        "Keep going for the distance set.",
    ], "Stay tall."),
    "concentration_curls": ([
        "Sit with one elbow on the inside of your thigh, holding a dumbbell.",
        "Curl it up to your shoulder.",
        "Lower it slowly. Do all reps, then switch arms.",
    ], "Keep your upper arm still."),
    "cross_body_crunch": ([
        "Lie on your back with knees bent, hands behind your head.",
        "Lift your shoulders and bring one elbow towards the opposite knee.",
        "Lower and switch sides.",
    ], "Keep your neck relaxed."),
    "cross_body_hammer_curl": ([
        "Stand holding two dumbbells at your sides, palms facing in.",
        "Curl one dumbbell across your body towards the opposite shoulder.",
        "Lower it and switch arms.",
    ], "Keep your elbow at your side."),
    "cross_over_with_bands": ([
        "Anchor a band behind you at shoulder height and hold an end in each hand.",
        "Hug your arms in until your hands meet in front of your chest.",
        "Return slowly.",
    ], "Keep a slight bend in your elbows."),
    "crucifix": ([
        "Stand holding a weight plate in each hand, arms straight out to the sides.",
        "Hold that position.",
        "Keep going for the time set.",
    ], "Stand tall and don't let your arms drop."),
    "crunch_hands_overhead": ([
        "Lie on your back with knees bent and arms straight over your head.",
        "Curl your upper body up, keeping your arms by your ears.",
        "Lower slowly.",
    ], "Keep your arms straight."),
    "crunch_legs_on_exercise_ball": ([
        "Lie on your back with your calves on an exercise ball.",
        "Curl your shoulders up towards your knees.",
        "Lower slowly.",
    ], "Keep your neck relaxed."),
    "crunches": ([
        "Lie on your back with knees bent and feet flat.",
        "Curl your shoulders up off the floor.",
        "Lower slowly.",
    ], "Breathe out as you come up."),
    "cuban_press": ([
        "Stand holding light dumbbells, upper arms out to the sides, elbows bent and hands hanging down.",
        "Keep your elbows still and turn your forearms up until they point to the ceiling.",
        "Press overhead until your arms are straight, then go back down the same way.",
    ], "Use light weights."),
    "deadlift_with_bands": ([
        "Set up a deadlift with bands attached to the bar.",
        "Lift the bar to standing.",
        "Lower it the same way.",
    ], "It gets harder near the top."),
    "deadlift_with_chains": ([
        "Set up a deadlift with chains on the bar.",
        "Lift the bar to standing.",
        "Lower it the same way.",
    ], "Keep your back flat."),
    "decline_barbell_bench_press": ([
        "Lie on a decline bench with your feet secured.",
        "Lower the bar to your lower chest.",
        "Press it back up.",
    ], "Use a spotter."),
    "decline_close_grip_bench_to_skull_crusher": ([
        "Lie on a decline bench holding a bar with a close grip.",
        "Lower it to your chest and press it up, then bend your elbows to lower it towards your forehead.",
        "Straighten your arms back up.",
    ], "Keep your elbows close."),
    "decline_crunch": ([
        "Lie on a decline bench with your feet secured.",
        "Curl your shoulders up.",
        "Lower slowly.",
    ], "Don't pull on your neck."),
    "decline_dumbbell_bench_press": ([
        "Lie on a decline bench holding two dumbbells.",
        "Lower them to your chest.",
        "Press them back up.",
    ], "Keep your feet secured."),
    "decline_dumbbell_flyes": ([
        "Lie on a decline bench holding two dumbbells above your chest.",
        "Open your arms out to the sides.",
        "Bring them back together.",
    ], "Keep a slight bend in your elbows."),
    "decline_dumbbell_triceps_extension": ([
        "Lie on a decline bench holding two dumbbells above your chest.",
        "Bend your elbows to lower them towards your ears.",
        "Straighten your arms.",
    ], "Keep your upper arms still."),
    "decline_ez_bar_triceps_extension": ([
        "Lie on a decline bench holding an EZ bar above you.",
        "Bend your elbows to lower it towards your forehead.",
        "Straighten your arms.",
    ], "Keep your upper arms still."),
    "decline_oblique_crunch": ([
        "Lie on a decline bench with your feet secured.",
        "Curl up and turn towards one side.",
        "Lower and switch sides.",
    ], "Turn from your waist."),
    "decline_push_up": ([
        "Get into a push-up position with your feet on a bench or step.",
        "Lower your chest to the floor.",
        "Push back up.",
    ], "Keep your body in one line."),
    "decline_reverse_crunch": ([
        "Lie on a decline bench with your head at the top, holding on behind your head.",
        "Lift your knees and hips towards your chest.",
        "Lower slowly.",
    ], "Don't swing your legs."),
    "decline_smith_press": ([
        "Lie on a decline bench under the Smith machine bar.",
        "Lower the bar to your lower chest.",
        "Press it back up.",
    ], "Keep your shoulder blades pulled back."),
    "deficit_deadlift": ([
        "Stand on a low platform with the bar over your feet.",
        "Bend your knees and grip the bar, back flat.",
        "Stand up tall and lower it.",
    ], "Keep your back flat."),
    "depth_jump_leap": ([
        "Stand on a box.",
        "Step off and as soon as you land, jump up and forward.",
        "Land softly and reset.",
    ], "Spend as little time on the ground as you can."),
    "dip_machine": ([
        "Sit in the machine holding the handles at your sides.",
        "Push the handles down until your arms are straight.",
        "Let them back up slowly.",
    ], "Keep your shoulders down."),
    "dips_chest_version": ([
        "Hold yourself up on the dip bars with straight arms.",
        "Lean forward a little and bend your elbows to lower your chest between the bars.",
        "Push back up to straight arms.",
    ], "Stop when your shoulders are level with your elbows."),
    "dips_triceps_version": ([
        "Hold yourself up on the dip bars with straight arms, body upright.",
        "Bend your elbows to lower yourself, elbows pointing back.",
        "Push back up to straight arms.",
    ], "Stay upright to work the backs of your arms."),
    "donkey_calf_raises": ([
        "Bend forward with your hands on a bench and the balls of your feet on a step, a partner sitting on your hips.",
        "Raise your heels as high as you can.",
        "Lower them slowly below the step.",
    ], "Keep your knees straight but soft."),
    "double_kettlebell_alternating_hang_clean": ([
        "Hold a kettlebell in each hand between your legs.",
        "Drive your hips forward and clean one kettlebell to your shoulder.",
        "Lower it and clean the other one.",
    ], "Keep the kettlebell close to your body."),
    "double_kettlebell_jerk": ([
        "Hold two kettlebells at your shoulders.",
        "Dip your knees, drive up hard and drop under the bells as you lock your arms overhead.",
        "Stand tall, then lower them to your shoulders.",
    ], "Use your legs to move the weight."),
    "double_kettlebell_push_press": ([
        "Hold two kettlebells at your shoulders.",
        "Dip your knees a little and drive up, pressing the bells overhead.",
        "Lower them back to your shoulders.",
    ], "The push starts in your legs."),
    "double_kettlebell_snatch": ([
        "Stand with two kettlebells between your feet.",
        "Swing them back, then drive your hips forward to bring them overhead in one move.",
        "Lower them back down between your legs.",
    ], "Learn the one-arm version first."),
    "double_kettlebell_windmill": ([
        "Hold one kettlebell overhead and one hanging in the other hand.",
        "Push your hip out and lower the bottom bell towards the floor, eyes on the top one.",
        "Stand back up. Do all reps, then switch sides.",
    ], "Keep the top arm locked."),
    "double_leg_butt_kick": ([
        "Stand with feet hip width.",
        "Jump up and kick both heels towards your bottom.",
        "Land softly and jump again.",
    ], "Land on the balls of your feet."),
    "downward_facing_balance": ([
        "Kneel behind an exercise ball and lie forward over it.",
        "Walk your hands out until only your feet are on the ball, body straight.",
        "Hold, then walk back.",
    ], "Keep your hips level."),
    "drag_curl": ([
        "Stand holding a barbell at your thighs, palms forward.",
        "Curl it up while dragging it up your body, elbows moving back.",
        "Lower it the same way.",
    ], "Keep the bar touching your body."),
    "drop_push": ([
        "Get into a push-up position with your hands on two low boxes.",
        "Drop your hands to the floor between the boxes and lower your chest.",
        "Push up hard back onto the boxes.",
    ], "Land with soft elbows."),
    "dumbbell_alternate_bicep_curl": ([
        "Stand holding a dumbbell in each hand at your sides, palms forward.",
        "Curl one dumbbell up to your shoulder.",
        "Lower it slowly, then curl the other.",
    ], "Keep your elbows by your sides."),
    "dumbbell_bench_press_with_neutral_grip": ([
        "Lie on a bench holding two dumbbells above your chest, palms facing each other.",
        "Lower them to the sides of your chest.",
        "Press them back up.",
    ], "Keep your elbows close."),
    "dumbbell_bicep_curl": ([
        "Stand holding a dumbbell in each hand, palms forward.",
        "Curl them up to your shoulders.",
        "Lower them slowly.",
    ], "Don't swing."),
    "dumbbell_clean": ([
        "Stand holding a dumbbell in each hand at your knees.",
        "Push your hips forward and pull the dumbbells up to your shoulders, dipping under them.",
        "Stand tall, then lower them.",
    ], "Power comes from your hips."),
    "dumbbell_floor_press": ([
        "Lie on the floor with knees bent, holding two dumbbells above your chest.",
        "Lower them until your upper arms touch the floor.",
        "Press them back up.",
    ], "Pause lightly at the bottom."),
    "dumbbell_flyes": ([
        "Lie on a bench holding two dumbbells above your chest, palms facing.",
        "Open your arms out to the sides until you feel a stretch.",
        "Bring them back together over your chest.",
    ], "Keep a slight bend in your elbows."),
    "dumbbell_incline_row": ([
        "Lie face down on an incline bench holding two dumbbells hanging down.",
        "Row them up to your ribs.",
        "Lower them slowly.",
    ], "Squeeze your shoulder blades together."),
    "dumbbell_incline_shoulder_raise": ([
        "Lie on an incline bench holding two dumbbells above your chest, arms straight.",
        "Push them higher by reaching your shoulders forward.",
        "Let your shoulders sink back.",
    ], "Only your shoulders move."),
    "dumbbell_lunges": ([
        "Stand holding a dumbbell in each hand at your sides.",
        "Step forward and lower until both knees are bent at about a right angle.",
        "Push back to the start and switch legs.",
    ], "Keep your chest up."),
    "dumbbell_lying_one_arm_rear_lateral_raise": ([
        "Lie on your side on a bench holding a dumbbell in your top hand.",
        "Raise your arm up towards the ceiling.",
        "Lower it slowly. Do all reps, then switch sides.",
    ], "Keep a slight bend in your elbow."),
    "dumbbell_lying_pronation": ([
        "Lie on a bench with your forearm resting on it, holding a light dumbbell, palm up.",
        "Turn your palm down.",
        "Turn it back up slowly.",
    ], "Only your forearm turns."),
    "dumbbell_lying_rear_lateral_raise": ([
        "Lie face down on an incline bench holding two dumbbells.",
        "Raise them out to the sides.",
        "Lower them slowly.",
    ], "Lift with the back of your shoulders."),
    "dumbbell_lying_supination": ([
        "Lie on a bench with your forearm resting on it, holding a light dumbbell, palm down.",
        "Turn your palm up.",
        "Turn it back down slowly.",
    ], "Only your forearm turns."),
    "dumbbell_one_arm_shoulder_press": ([
        "Stand or sit holding one dumbbell at your shoulder.",
        "Press it straight overhead.",
        "Lower it back. Do all reps, then switch arms.",
    ], "Don't lean to the side."),
    "dumbbell_one_arm_triceps_extension": ([
        "Hold a dumbbell overhead with one hand.",
        "Bend your elbow to lower it behind your head.",
        "Straighten your arm. Do all reps, then switch.",
    ], "Keep your elbow pointing up."),
    "dumbbell_one_arm_upright_row": ([
        "Stand holding one dumbbell in front of your thigh.",
        "Pull it up towards your chin, elbow leading.",
        "Lower it slowly. Do all reps, then switch.",
    ], "Stop at chest height if your shoulder pinches."),
    "dumbbell_prone_incline_curl": ([
        "Lie face down on an incline bench, dumbbells hanging down.",
        "Curl them up towards your shoulders.",
        "Lower them slowly.",
    ], "Keep your upper arms pointing down."),
    "dumbbell_raise": ([
        "Stand holding two dumbbells in front of your thighs.",
        "Raise them up and out in front of you to shoulder height.",
        "Lower slowly.",
    ], "No swinging."),
    "dumbbell_rear_lunge": ([
        "Stand holding a dumbbell in each hand.",
        "Step back with one foot and lower until both knees are bent.",
        "Push back up to standing. Alternate legs.",
    ], "Keep most of your weight on the front foot."),
    "dumbbell_scaption": ([
        "Stand holding two light dumbbells at your sides, thumbs up.",
        "Raise them up at an angle in front of you, in a V shape, to shoulder height.",
        "Lower slowly.",
    ], "Keep your shoulders down."),
    "dumbbell_seated_box_jump": ([
        "Sit on a box holding light dumbbells.",
        "Stand up fast and jump onto a second box in front of you.",
        "Step down and sit again.",
    ], "Land softly."),
    "dumbbell_seated_one_leg_calf_raise": ([
        "Sit with one foot's ball on a step and a dumbbell on that knee.",
        "Raise your heel as high as you can.",
        "Lower it slowly. Do all reps, then switch.",
    ], "Pause at the top."),
    "dumbbell_shrug": ([
        "Stand holding a dumbbell in each hand at your sides.",
        "Lift your shoulders straight up towards your ears.",
        "Lower them slowly.",
    ], "Straight up and down, no rolling."),
    "dumbbell_side_bend": ([
        "Stand holding a dumbbell in one hand, the other hand on your hip.",
        "Bend to that side as far as is comfortable, letting the dumbbell slide down your leg.",
        "Come back up. Do all reps, then switch sides.",
    ], "Bend straight sideways."),
    "dumbbell_squat": ([
        "Stand holding a dumbbell in each hand at your sides.",
        "Sit down between your heels.",
        "Stand back up.",
    ], "Keep your chest up."),
    "dumbbell_squat_to_a_bench": ([
        "Stand in front of a bench holding two dumbbells.",
        "Squat until you lightly touch the bench.",
        "Stand back up.",
    ], "Don't sit down fully."),
    "dumbbell_step_ups": ([
        "Stand facing a box holding two dumbbells.",
        "Step up and stand tall on the box.",
        "Step down. Alternate legs.",
    ], "Push through the foot on the box."),
    "dumbbell_tricep_extension_pronated_grip": ([
        "Lie on a bench holding two dumbbells above you, palms facing your feet.",
        "Bend your elbows to lower them beside your head.",
        "Straighten your arms.",
    ], "Keep your upper arms still."),
    "elbow_to_knee": ([
        "Lie on your back with hands behind your head and knees bent.",
        "Lift your shoulders and bring one elbow to the opposite knee.",
        "Switch sides.",
    ], "Keep a steady pace."),
    "elevated_back_lunge": ([
        "Stand on a low step with a barbell on your upper back.",
        "Step back off the step and lower your back knee towards the floor.",
        "Push back up onto the step. Alternate legs.",
    ], "Keep your front knee over your foot."),
    "elevated_cable_rows": ([
        "Sit on a box at a low cable, holding the handle with straight arms.",
        "Pull the handle to your stomach.",
        "Let it back slowly.",
    ], "Squeeze your shoulder blades together."),
    "exercise_ball_crunch": ([
        "Sit on an exercise ball and walk forward until your lower back rests on it.",
        "Curl your shoulders up.",
        "Lower back over the ball slowly.",
    ], "Keep your feet planted."),
    "exercise_ball_pull_in": ([
        "Get into a push-up position with your shins on an exercise ball.",
        "Pull your knees in towards your chest.",
        "Roll the ball back out.",
    ], "Keep your back flat."),
    "extended_range_one_arm_kettlebell_floor_press": ([
        "Lie on the floor holding a kettlebell above your chest, with your arm a little out to the side.",
        "Lower it until your elbow touches the floor.",
        "Press it back up. Do all reps, then switch arms.",
    ], "Keep your wrist straight."),
    "external_rotation": ([
        "Lie on your side holding a light dumbbell in your top hand, elbow bent at your side.",
        "Rotate your forearm up towards the ceiling.",
        "Lower it slowly. Do all reps, then switch.",
    ], "Keep your elbow against your side."),
    "external_rotation_with_band": ([
        "Hold a band in front of you with elbows bent at your sides.",
        "Rotate your forearms out to the sides.",
        "Return slowly.",
    ], "Keep your elbows tucked."),
    "external_rotation_with_cable": ([
        "Stand side-on to a cable at elbow height, holding it with the far hand.",
        "Rotate your forearm out, away from your body.",
        "Return slowly. Do all reps, then switch.",
    ], "Keep your elbow tucked."),
    "ez_bar_curl": ([
        "Stand holding an EZ bar at your thighs.",
        "Curl it up to your shoulders.",
        "Lower it slowly.",
    ], "Keep your elbows still."),
    "ez_bar_skullcrusher": ([
        "Lie on a bench holding an EZ bar above your chest.",
        "Bend your elbows to lower it towards your forehead.",
        "Straighten your arms.",
    ], "Keep your upper arms still."),
    "farmer_s_walk": ([
        "Pick up a heavy dumbbell in each hand.",
        "Walk with short, steady steps.",
        "Keep going for the distance or time set.",
    ], "Stand tall with your shoulders back."),
    "fast_skipping": ([
        "Stand tall.",
        "Skip forward quickly, driving your knees up.",
        "Keep going for the distance set.",
    ], "Stay on the balls of your feet."),
    "finger_curls": ([
        "Sit holding a barbell with your palms up, forearms on your thighs.",
        "Let the bar roll down to your fingertips.",
        "Curl it back into your hand.",
    ], "Use a light weight."),
    "flat_bench_cable_flyes": ([
        "Lie on a bench between two low cables, handles above your chest.",
        "Open your arms out to the sides.",
        "Bring them back together.",
    ], "Keep a slight bend in your elbows."),
    "flat_bench_leg_pull_in": ([
        "Sit on the end of a bench, hands behind you, legs straight out.",
        "Pull your knees in towards your chest.",
        "Straighten your legs back out.",
    ], "Lean back a little."),
    "flat_bench_lying_leg_raise": ([
        "Lie on a bench holding the sides behind your head.",
        "Lift your legs until they point up.",
        "Lower them slowly.",
    ], "Don't let your lower back arch."),
    "flexor_incline_dumbbell_curls": ([
        "Sit on an incline bench holding a dumbbell, palm up.",
        "Curl only your wrist and fingers up.",
        "Lower slowly.",
    ], "Small movement."),
    "floor_glute_ham_raise": ([
        "Kneel with a partner holding your ankles.",
        "Lower your body forward slowly, as far as you can control.",
        "Use your hands to push back up.",
    ], "Keep your hips straight."),
    "floor_press": ([
        "Lie on the floor under a barbell, knees bent.",
        "Lower the bar until your upper arms touch the floor.",
        "Press it back up.",
    ], "Pause at the bottom."),
    "floor_press_with_chains": ([
        "Set up a floor press with chains on the bar.",
        "Lower until your upper arms touch the floor.",
        "Press it back up.",
    ], "Keep your elbows tucked."),
    "forward_drag_with_press": ([
        "Hold the sled straps at your chest.",
        "Step back, then press your arms forward as you walk backwards.",
        "Keep going for the distance set.",
    ], "Stay low."),
    "frankenstein_squat": ([
        "Rest a barbell on your shoulders with arms straight out in front.",
        "Squat down as low as you can.",
        "Stand back up.",
    ], "Stay upright so the bar doesn't fall."),
    "freehand_jump_squat": ([
        "Stand with feet shoulder width.",
        "Squat down, then jump as high as you can.",
        "Land softly and go straight into the next one.",
    ], "Land with bent knees."),
    "frog_sit_ups": ([
        "Lie on your back with the soles of your feet together, knees out.",
        "Sit up with your arms reaching forward.",
        "Lower slowly.",
    ], "Keep your feet together."),
    "front_barbell_squat": ([
        "Rest the bar on the front of your shoulders, elbows high.",
        "Squat down as low as you can.",
        "Stand back up.",
    ], "Keep your elbows up."),
    "front_barbell_squat_to_a_bench": ([
        "Rest the bar on the front of your shoulders in front of a bench.",
        "Squat until you touch the bench.",
        "Stand back up.",
    ], "Keep your chest up."),
    "front_box_jump": ([
        "Stand facing a box.",
        "Jump onto it, landing softly.",
        "Step down and reset.",
    ], "Land with bent knees."),
    "front_cable_raise": ([
        "Stand facing away from a low cable, handle between your legs.",
        "Raise your arm forward to shoulder height.",
        "Lower slowly.",
    ], "No swinging."),
    "front_cone_hops_or_hurdle_hops": ([
        "Set out a line of cones or low hurdles.",
        "Hop over each one with both feet together.",
        "Keep going down the line.",
    ], "Spend little time on the ground."),
    "front_dumbbell_raise": ([
        "Stand holding two dumbbells in front of your thighs.",
        "Raise one or both in front of you to shoulder height.",
        "Lower slowly.",
    ], "Keep a slight bend in your elbows."),
    "front_incline_dumbbell_raise": ([
        "Sit back on an incline bench holding two dumbbells at your sides.",
        "Raise them forward to shoulder height.",
        "Lower slowly.",
    ], "No swinging."),
    "front_plate_raise": ([
        "Stand holding a weight plate with both hands at your thighs.",
        "Raise it forward to shoulder height.",
        "Lower slowly.",
    ], "Keep your arms almost straight."),
    "front_raise_and_pullover": ([
        "Lie on a bench holding a barbell at your thighs.",
        "Raise it in an arc over your chest and back past your head.",
        "Bring it back the same way.",
    ], "Use a light weight."),
    "front_squat_clean_grip": ([
        "Rest the bar on the front of your shoulders with your fingers under it.",
        "Squat down.",
        "Stand back up.",
    ], "Keep your elbows high."),
    "front_squats_with_two_kettlebells": ([
        "Hold two kettlebells at your shoulders.",
        "Squat down.",
        "Stand back up.",
    ], "Keep your chest up."),
    "front_two_dumbbell_raise": ([
        "Stand holding two dumbbells in front of your thighs.",
        "Raise both forward to shoulder height.",
        "Lower slowly.",
    ], "No swinging."),
    "full_range_of_motion_lat_pulldown": ([
        "Sit at a pulldown holding the bar wide.",
        "Pull it down to your upper chest.",
        "Let it all the way back up.",
    ], "Get a full stretch at the top."),
    "gironda_sternum_chins": ([
        "Hang from a bar with a medium grip.",
        "Pull up and lean back so your lower chest comes to the bar.",
        "Lower slowly.",
    ], "Advanced; start with regular chin-ups."),
    "glute_ham_raise": ([
        "Set yourself in the machine with your knees on the pad and ankles locked in.",
        "Lower your body forward, then pull yourself back up with your hamstrings.",
        "Repeat under control.",
    ], "Keep your hips straight."),
    "glute_kickback": ([
        "Kneel on all fours.",
        "Kick one leg back and up, knee bent.",
        "Lower it. Do all reps, then switch.",
    ], "Squeeze your glutes at the top."),
    "good_morning": ([
        "Rest a bar on your upper back.",
        "Push your hips back and lean forward with a flat back.",
        "Stand back up.",
    ], "Keep your back flat."),
    "good_morning_off_pins": ([
        "Set the bar on pins at about hip height and get under it.",
        "Stand up out of the bent-over position.",
        "Lower back to the pins.",
    ], "Keep your back flat."),
    "gorilla_chin_crunch": ([
        "Hang from a bar with your knees bent.",
        "Pull up and lift your knees at the same time.",
        "Lower slowly.",
    ], "Don't swing."),
    "hack_squat": ([
        "Stand in the machine with your back against the pad.",
        "Squat down as low as is comfortable.",
        "Push back up.",
    ], "Keep your back against the pad."),
    "hammer_curls": ([
        "Stand holding two dumbbells, palms facing in.",
        "Curl them up to your shoulders.",
        "Lower slowly.",
    ], "Keep your elbows still."),
    "hammer_grip_incline_db_bench_press": ([
        "Lie on an incline bench holding two dumbbells, palms facing each other.",
        "Lower them to your chest.",
        "Press them back up.",
    ], "Keep your elbows close."),
    "handstand_push_ups": ([
        "Kick up into a handstand against a wall.",
        "Lower your head towards the floor.",
        "Push back up.",
    ], "Advanced: start with pike push-ups."),
    "hang_clean": ([
        "Stand holding the bar at your thighs.",
        "Dip slightly, then drive up and pull under to catch the bar on your shoulders.",
        "Stand tall.",
    ], "Keep the bar close."),
    "hang_clean_below_the_knees": ([
        "Start with the bar just below your knees.",
        "Drive up and catch it on your shoulders.",
        "Stand tall.",
    ], "Keep your back flat."),
    "hang_snatch": ([
        "Stand holding the bar at your thighs with a wide grip.",
        "Dip slightly, then drive up and pull yourself under the bar, catching it overhead with straight arms.",
        "Stand tall, then lower the bar.",
    ], "Learn it with a coach."),
    "hang_snatch_below_knees": ([
        "Start with a wide grip and the bar just below your knees.",
        "Drive up and catch the bar overhead with straight arms in a squat.",
        "Stand tall.",
    ], "Keep the bar close to your body."),
    "hanging_bar_good_morning": ([
        "Hang a barbell from straps in a rack at about hip height and get under it.",
        "Stand up out of the bent-over position with a flat back.",
        "Lower back down with control.",
    ], "Keep your back flat."),
    "hanging_pike": ([
        "Hang from a bar with straight arms.",
        "Lift your straight legs up towards the bar.",
        "Lower them slowly.",
    ], "No swinging."),
    "heaving_snatch_balance": ([
        "Stand with a bar on your upper back, wide grip.",
        "Dip, then push the bar up as you drop into a squat with straight arms overhead.",
        "Stand up tall.",
    ], "Advanced; start with just the bar."),
    "heavy_bag_thrust": ([
        "Stand in front of a hanging heavy bag.",
        "Push it away hard with both hands, stepping into it.",
        "Let it swing back and push again.",
    ], "Push from your legs and hips."),
    "high_cable_curls": ([
        "Stand between two high cables, arms out to the sides holding the handles.",
        "Curl the handles towards your head.",
        "Straighten your arms slowly.",
    ], "Keep your upper arms level."),
    "hip_extension_with_bands": ([
        "Loop a band around one ankle and anchor it in front of you.",
        "Push that leg back behind you.",
        "Bring it forward slowly. Do all reps, then switch.",
    ], "Stand tall and hold on for balance."),
    "hip_flexion_with_band": ([
        "Loop a band around one ankle and anchor it behind you.",
        "Lift that knee forward and up.",
        "Lower it slowly. Do all reps, then switch.",
    ], "Stand tall."),
    "hip_lift_with_band": ([
        "Lie on your back with a band across your hips, held down by your hands.",
        "Push through your heels to lift your hips.",
        "Lower slowly.",
    ], "Squeeze your glutes at the top."),
    "hurdle_hops": ([
        "Set out a line of low hurdles.",
        "Hop over each one with both feet, knees up.",
        "Keep going down the line.",
    ], "Land softly and bounce straight into the next."),
    "hyperextensions_back_extensions": ([
        "Lock your ankles in the bench with the pad at your hips.",
        "Lower your upper body towards the floor with a flat back.",
        "Lift back up until your body is in a straight line.",
    ], "Don't arch past straight."),
    "hyperextensions_with_no_hyperextension_bench": ([
        "Lie face down on a bench with your hips at the edge and a partner holding your legs.",
        "Lower your upper body towards the floor.",
        "Lift back up until your body is straight.",
    ], "Move slowly and keep your back flat."),
    "incline_barbell_triceps_extension": ([
        "Lie on an incline bench holding a barbell above you.",
        "Bend your elbows to lower it behind your head.",
        "Straighten your arms.",
    ], "Keep your upper arms still."),
    "incline_bench_pull": ([
        "Lie face down on an incline bench holding a barbell below you with straight arms.",
        "Row it up towards the bench.",
        "Lower it slowly.",
    ], "Squeeze your shoulder blades together."),
    "incline_cable_chest_press": ([
        "Lie on an incline bench between two low cables, handles at your chest.",
        "Press them up until your arms are straight.",
        "Lower slowly.",
    ], "Keep your shoulder blades pulled back."),
    "incline_cable_flye": ([
        "Lie on an incline bench between two low cables, handles above your chest.",
        "Open your arms out to the sides.",
        "Bring them back together.",
    ], "Keep a slight bend in your elbows."),
    "incline_dumbbell_bench_with_palms_facing_in": ([
        "Lie on an incline bench holding two dumbbells, palms facing each other.",
        "Lower them to your chest.",
        "Press them up.",
    ], "Keep your elbows close."),
    "incline_dumbbell_curl": ([
        "Sit back on an incline bench, dumbbells hanging at your sides.",
        "Curl them up to your shoulders.",
        "Lower them all the way.",
    ], "Keep your upper arms still."),
    "incline_dumbbell_flyes": ([
        "Lie on an incline bench holding two dumbbells above your chest.",
        "Open your arms out to the sides.",
        "Bring them back together.",
    ], "Keep a slight bend in your elbows."),
    "incline_dumbbell_flyes_with_a_twist": ([
        "Lie on an incline bench holding two dumbbells above you, palms facing.",
        "Open your arms, then turn your palms in towards you as you bring them back together.",
        "Reset and go again.",
    ], "Use a light weight."),
    "incline_dumbbell_press": ([
        "Lie on an incline bench holding two dumbbells at your chest.",
        "Press them up until your arms are straight.",
        "Lower them slowly.",
    ], "Keep your shoulder blades pulled back."),
    "incline_hammer_curls": ([
        "Sit back on an incline bench, dumbbells hanging, palms facing in.",
        "Curl them up to your shoulders.",
        "Lower slowly.",
    ], "Keep your upper arms still."),
    "incline_inner_biceps_curl": ([
        "Sit back on an incline bench, dumbbells hanging, palms out.",
        "Curl them up and out to the sides.",
        "Lower slowly.",
    ], "Keep your elbows close."),
    "incline_push_up": ([
        "Place your hands on a bench or step, body straight.",
        "Lower your chest to the edge.",
        "Push back up.",
    ], "Keep your body in one line."),
    "incline_push_up_close_grip": ([
        "Place your hands close together on a bench, body straight.",
        "Lower your chest to your hands.",
        "Push back up.",
    ], "Keep your elbows close."),
    "incline_push_up_depth_jump": ([
        "Stand in front of a box.",
        "Drop your hands onto it into an incline push-up, then push off hard back to standing.",
        "Reset and go again.",
    ], "Push fast."),
    "incline_push_up_medium": ([
        "Place your hands shoulder width on a bench.",
        "Lower your chest to the bench.",
        "Push back up.",
    ], "Keep your body straight."),
    "incline_push_up_reverse_grip": ([
        "Place your hands on a bench with fingers pointing towards you.",
        "Lower your chest.",
        "Push back up.",
    ], "Keep your elbows close."),
    "incline_push_up_wide": ([
        "Place your hands wide on a bench.",
        "Lower your chest.",
        "Push back up.",
    ], "Keep your body straight."),
    "internal_rotation_with_band": ([
        "Anchor a band at elbow height to one side, holding it in the near hand, elbow bent.",
        "Rotate your forearm across your stomach.",
        "Return slowly. Do all reps, then switch.",
    ], "Keep your elbow tucked."),
    "inverted_row_with_straps": ([
        "Hold rings or straps and lean back with straight arms, body straight.",
        "Pull your chest up to your hands.",
        "Lower slowly.",
    ], "Keep your body in one line."),
    "isometric_chest_squeezes": ([
        "Press your palms together in front of your chest.",
        "Squeeze as hard as you can.",
        "Hold for the time set, then relax.",
    ], "Breathe normally."),
    "isometric_neck_exercise_front_and_back": ([
        "Place your hands on your forehead.",
        "Push your head forward against your hands without moving it. Hold.",
        "Then do the same with your hands behind your head.",
    ], "Push gently at first."),
    "isometric_neck_exercise_sides": ([
        "Place one hand on the side of your head.",
        "Push your head into your hand without moving it. Hold.",
        "Switch sides.",
    ], "Push gently at first."),
    "isometric_wipers": ([
        "Get into a push-up position with your feet wide.",
        "Shift your weight over one hand, then the other.",
        "Keep going side to side.",
    ], "Keep your hips level."),
    "jackknife_sit_up": ([
        "Lie on your back with arms and legs straight.",
        "Lift your arms and legs together to meet over your hips.",
        "Lower slowly.",
    ], "Keep your arms and legs straight."),
    "janda_sit_up": ([
        "Lie on your back, knees bent, pushing your heels into the floor.",
        "Sit up slowly while keeping your heels pressed down.",
        "Lower slowly.",
    ], "Pressing the heels keeps it on your stomach."),
    "jefferson_squats": ([
        "Straddle a barbell, one hand in front and one behind.",
        "Squat down and stand up holding the bar between your legs.",
        "Switch hands and feet halfway.",
    ], "Keep your back flat."),
    "jerk_balance": ([
        "Hold a bar overhead with your feet split.",
        "Step forward and drop into a deeper split.",
        "Stand back up.",
    ], "Advanced."),
    "jerk_dip_squat": ([
        "Hold a barbell on the front of your shoulders.",
        "Dip a little at the knees and stop.",
        "Drive back up.",
    ], "Keep your chest upright."),
    "jm_press": ([
        "Lie on a bench with a close grip on the bar.",
        "Lower the bar towards your chin by bending your elbows and moving them forward.",
        "Press it back up.",
    ], "Use a light weight while you learn it."),
    "keg_load": ([
        "Pick up the keg from the floor.",
        "Carry it to the platform.",
        "Load it on top.",
    ], "Keep the keg close."),
    "kettlebell_arnold_press": ([
        "Hold a kettlebell at your shoulder, palm facing you.",
        "Press it overhead, turning your palm forward.",
        "Lower it back. Do all reps, then switch.",
    ], "Keep your stomach tight."),
    "kettlebell_dead_clean": ([
        "Stand over a kettlebell on the floor.",
        "Swing it up straight from the floor to your shoulder.",
        "Lower it back down.",
    ], "Power comes from your hips."),
    "kettlebell_figure_8": ([
        "Stand with feet wide holding a kettlebell.",
        "Pass it between your legs in a figure-8 pattern.",
        "Keep going.",
    ], "Keep your back flat."),
    "kettlebell_halo": ([
        "Hold a kettlebell upside down by the handle at your chest.",
        "Circle it around your head.",
        "Switch directions.",
    ], "Keep your stomach tight."),
    "kettlebell_halo_with_overhead_extension": ([
        "Hold a kettlebell upside down at your chest.",
        "Circle it around your head, then press it straight up.",
        "Repeat, switching directions.",
    ], "Keep your stomach tight."),
    "kettlebell_hang_clean": ([
        "Hold a kettlebell between your legs.",
        "Drive your hips forward and pull it to your shoulder.",
        "Lower it back down.",
    ], "Keep it close."),
    "kettlebell_one_legged_deadlift": ([
        "Stand on one leg holding a kettlebell.",
        "Hinge forward, lowering the kettlebell towards the floor.",
        "Stand back up. Do all reps, then switch.",
    ], "Keep your hips level."),
    "kettlebell_overhead_triceps_extension": ([
        "Hold a kettlebell overhead with both hands.",
        "Bend your elbows to lower it behind your head.",
        "Straighten your arms.",
    ], "Keep your elbows up."),
    "kettlebell_pass_between_the_legs": ([
        "Stand with feet wide holding a kettlebell.",
        "Pass it from one hand to the other between your legs.",
        "Keep going.",
    ], "Keep your back flat."),
    "kettlebell_pirate_ships": ([
        "Hold a kettlebell with both hands at your hips.",
        "Swing it up and over to one side, then the other.",
        "Keep going.",
    ], "Turn from your waist."),
    "kettlebell_pistol_squat": ([
        "Hold a kettlebell at your chest and stand on one leg.",
        "Squat down on that leg.",
        "Stand back up. Do all reps, then switch.",
    ], "Advanced: start with a box behind you."),
    "kettlebell_seated_press": ([
        "Sit on the floor holding a kettlebell at your shoulder.",
        "Press it overhead.",
        "Lower it back. Do all reps, then switch.",
    ], "Sit tall."),
    "kettlebell_seesaw_press": ([
        "Hold two kettlebells at your shoulders.",
        "Press one up as you lower the other.",
        "Keep alternating.",
    ], "Keep your stomach tight."),
    "kettlebell_sumo_high_pull": ([
        "Stand wide holding a kettlebell between your legs.",
        "Drive your hips forward and pull it up to your chin.",
        "Lower it with control.",
    ], "Elbows high."),
    "kettlebell_thruster": ([
        "Hold a kettlebell at your shoulder.",
        "Squat, then stand and press it overhead.",
        "Lower it back.",
    ], "Use your legs."),
    "kettlebell_turkish_get_up_lunge_style": ([
        "Lie on your back holding a kettlebell straight up.",
        "Stand up, keeping it overhead, via a lunge.",
        "Reverse to lie down. Do all reps, then switch.",
    ], "Keep your eyes on the kettlebell."),
    "kettlebell_turkish_get_up_squat_style": ([
        "Lie on your back holding a kettlebell straight up.",
        "Stand up, keeping it overhead, via a squat.",
        "Reverse to lie down.",
    ], "Keep your eyes on the kettlebell."),
    "kettlebell_windmill": ([
        "Hold a kettlebell overhead.",
        "Push your hip out and bend down to touch the floor.",
        "Stand back up. Do all reps, then switch.",
    ], "Keep your arm straight."),
    "kipping_muscle_up": ([
        "Hang from a bar.",
        "Swing and pull up, then push yourself over the bar.",
        "Lower down.",
    ], "Advanced."),
    "knee_hip_raise_on_parallel_bars": ([
        "Hold yourself up on dip bars with straight arms.",
        "Lift your knees up towards your chest.",
        "Lower slowly.",
    ], "Don't swing."),
    "knee_tuck_jump": ([
        "Stand with feet hip width.",
        "Jump up and bring your knees to your chest.",
        "Land softly and repeat.",
    ], "Land with soft knees."),
    "kneeling_arm_drill": ([
        "Kneel tall.",
        "Swing your arms as if sprinting.",
        "Keep going for the time set.",
    ], "Keep your elbows bent."),
    "kneeling_cable_crunch_with_alternating_oblique_twists": ([
        "Kneel in front of a high cable holding a rope.",
        "Crunch down and turn to one side.",
        "Come up and switch sides.",
    ], "Move from your stomach."),
    "kneeling_cable_triceps_extension": ([
        "Kneel facing away from a cable, holding a rope behind your head.",
        "Straighten your arms forward.",
        "Return slowly.",
    ], "Keep your elbows up."),
    "kneeling_high_pulley_row": ([
        "Kneel in front of a high cable holding a bar.",
        "Pull it down to your chest.",
        "Return slowly.",
    ], "Squeeze your shoulder blades."),
    "kneeling_jump_squat": ([
        "Kneel with a barbell on your upper back.",
        "Jump up onto your feet into a squat.",
        "Stand, then kneel again.",
    ], "Advanced."),
    "kneeling_single_arm_high_pulley_row": ([
        "Kneel in front of a high cable holding a handle in one hand.",
        "Pull it down to your side.",
        "Return slowly. Do all reps, then switch.",
    ], "Squeeze your shoulder blade."),
    "kneeling_squat": ([
        "Kneel with a barbell on your upper back.",
        "Sit back onto your heels.",
        "Push your hips forward to kneel tall.",
    ], "Squeeze your glutes."),
    "landmine_180_s": ([
        "Hold the end of a landmine bar with both hands, arms straight.",
        "Swing it from one hip to the other in an arc.",
        "Keep going.",
    ], "Turn from your waist."),
    "landmine_linear_jammer": ([
        "Hold the end of a landmine bar at your shoulder in a squat.",
        "Stand up and press the bar forward.",
        "Lower back.",
    ], "Push from your legs."),
    "lateral_bound": ([
        "Stand on one leg.",
        "Jump sideways onto the other leg.",
        "Jump back and keep going.",
    ], "Land softly."),
    "lateral_box_jump": ([
        "Stand beside a box.",
        "Jump sideways onto it.",
        "Step down and repeat.",
    ], "Land softly."),
    "lateral_cone_hops": ([
        "Stand beside a line of cones.",
        "Hop sideways over each one.",
        "Keep going.",
    ], "Spend little time on the ground."),
    "lateral_raise_with_bands": ([
        "Stand on a band, holding an end in each hand.",
        "Raise your arms out to the sides to shoulder height.",
        "Lower slowly.",
    ], "Keep a slight bend in your elbows."),
    "leg_extensions": ([
        "Sit in the machine with the pad on your lower shins.",
        "Straighten your legs.",
        "Lower slowly.",
    ], "Pause at the top."),
    "leg_lift": ([
        "Stand next to a support.",
        "Lift one leg straight out to the side.",
        "Lower slowly. Do all reps, then switch.",
    ], "Stand tall."),
    "leg_over_floor_press": ([
        "Lie on the floor with a kettlebell in one hand and the same-side leg crossed over the other.",
        "Press the kettlebell up.",
        "Lower it. Do all reps, then switch.",
    ], "Keep your wrist straight."),
    "leg_pull_in": ([
        "Lie on your back with legs straight.",
        "Pull your knees in towards your chest.",
        "Straighten your legs back out.",
    ], "Keep your lower back on the floor."),
    "leverage_chest_press": ([
        "Sit in the machine with the handles at chest height.",
        "Press them forward.",
        "Return slowly.",
    ], "Keep your back against the pad."),
    "leverage_deadlift": ([
        "Stand in the machine holding the handles.",
        "Stand up tall.",
        "Lower slowly.",
    ], "Keep your back flat."),
    "leverage_decline_chest_press": ([
        "Sit in the machine with the handles at lower chest height.",
        "Press them down and forward.",
        "Return slowly.",
    ], "Keep your back against the pad."),
    "leverage_high_row": ([
        "Sit in the machine holding the high handles.",
        "Pull them down and back.",
        "Return slowly.",
    ], "Squeeze your shoulder blades."),
    "leverage_incline_chest_press": ([
        "Sit in the machine with the handles at upper chest height.",
        "Press them up and forward.",
        "Return slowly.",
    ], "Keep your back against the pad."),
    "leverage_iso_row": ([
        "Sit in the machine holding the handles.",
        "Pull them back to your sides.",
        "Return slowly.",
    ], "Squeeze your shoulder blades."),
    "leverage_shoulder_press": ([
        "Sit in the machine holding the handles at shoulder height.",
        "Press them up.",
        "Lower slowly.",
    ], "Keep your back against the pad."),
    "leverage_shrug": ([
        "Stand in the machine holding the handles.",
        "Lift your shoulders towards your ears.",
        "Lower slowly.",
    ], "Straight up and down."),
    "linear_3_part_start_technique": ([
        "Get into a sprinter's start position.",
        "Push off and drive forward for three steps.",
        "Reset and repeat.",
    ], "Stay low on the first steps."),
    "linear_acceleration_wall_drill": ([
        "Lean into a wall with straight arms, body at an angle.",
        "Drive one knee up, then switch legs quickly like sprinting.",
        "Keep going for the time set.",
    ], "Keep your body in a straight line."),
    "linear_depth_jump": ([
        "Stand on a box.",
        "Step off and as soon as you land, jump straight up.",
        "Land softly and reset.",
    ], "Spend as little time on the ground as you can."),
    "log_lift": ([
        "Stand behind the log and roll or pull it up to your chest.",
        "Press it overhead until your arms are straight.",
        "Lower it back to your chest, then to the floor.",
    ], "Keep your stomach tight."),
    "london_bridges": ([
        "Hold a thick rope hanging from above.",
        "Walk your feet out until you are leaning back, then climb hand over hand.",
        "Lower yourself back down.",
    ], "Keep your body straight."),
    "low_cable_crossover": ([
        "Stand between two low cables, handles at your sides.",
        "Bring your hands up and together in front of your chest.",
        "Lower them back out slowly.",
    ], "Keep a slight bend in your elbows."),
    "low_cable_triceps_extension": ([
        "Face away from a low cable holding a rope behind your head.",
        "Straighten your arms up overhead.",
        "Bend your elbows to lower it.",
    ], "Keep your elbows pointing up."),
    "low_pulley_row_to_neck": ([
        "Sit at a low cable holding a rope or bar.",
        "Pull it towards your neck, elbows high.",
        "Return slowly.",
    ], "Squeeze your upper back."),
    "lunge_pass_through": ([
        "Hold a kettlebell in one hand and step forward into a lunge.",
        "Hand the kettlebell under your front thigh to your other hand.",
        "Step back and repeat with the other leg.",
    ], "Keep your chest up."),
    "lunge_sprint": ([
        "Set up in a lunge stance in the machine.",
        "Drive forward quickly, switching legs.",
        "Keep going for the time set.",
    ], "Stay low."),
    "lying_cable_curl": ([
        "Lie on your back with your feet towards a low cable, holding a bar at your thighs.",
        "Curl the bar up towards your shoulders.",
        "Lower it slowly.",
    ], "Keep your elbows by your sides."),
    "lying_cambered_barbell_row": ([
        "Lie face down on a high bench holding a cambered bar below you.",
        "Row it up as high as you can.",
        "Lower it slowly.",
    ], "Squeeze your shoulder blades."),
    "lying_close_grip_bar_curl_on_high_pulley": ([
        "Lie on your back under a high cable holding a bar with a close grip.",
        "Curl the bar towards your forehead.",
        "Straighten your arms slowly.",
    ], "Keep your upper arms still."),
    "lying_close_grip_barbell_triceps_extension_behind_the_head": ([
        "Lie on a bench holding a bar with a close grip above you.",
        "Bend your elbows to lower it behind your head.",
        "Straighten your arms.",
    ], "Keep your elbows pointing up."),
    "lying_close_grip_barbell_triceps_press_to_chin": ([
        "Lie on a bench holding a bar with a close grip above you.",
        "Bend your elbows to bring it towards your chin.",
        "Straighten your arms.",
    ], "Keep your elbows close."),
    "lying_dumbbell_tricep_extension": ([
        "Lie on a bench holding two dumbbells above you, palms facing.",
        "Bend your elbows to lower them beside your head.",
        "Straighten your arms.",
    ], "Keep your upper arms still."),
    "lying_face_down_plate_neck_resistance": ([
        "Lie face down on a bench with your head off the end, a light plate on the back of your head.",
        "Lift your head up slowly.",
        "Lower it slowly.",
    ], "Use a very light plate."),
    "lying_face_up_plate_neck_resistance": ([
        "Lie on your back on a bench with your head off the end, a light plate on your forehead.",
        "Lift your chin towards your chest.",
        "Lower slowly.",
    ], "Use a very light plate."),
    "lying_high_bench_barbell_curl": ([
        "Lie face down on a high bench holding a barbell with arms hanging down.",
        "Curl it up towards your face.",
        "Lower it slowly.",
    ], "Keep your upper arms still."),
    "lying_leg_curls": ([
        "Lie face down in the machine with the pad behind your ankles.",
        "Curl your heels towards your bottom.",
        "Lower slowly.",
    ], "Keep your hips on the pad."),
    "lying_machine_squat": ([
        "Lie in the machine with your shoulders under the pads.",
        "Lower by bending your knees.",
        "Push back up.",
    ], "Keep your back flat on the pad."),
    "lying_one_arm_lateral_raise": ([
        "Lie on your side holding a dumbbell in your top hand.",
        "Raise your arm up to point at the ceiling.",
        "Lower slowly. Do all reps, then switch.",
    ], "Keep a slight bend in your elbow."),
    "lying_rear_delt_raise": ([
        "Lie face down on a bench holding two dumbbells.",
        "Raise them out to the sides.",
        "Lower slowly.",
    ], "Lift with the back of your shoulders."),
    "lying_supine_dumbbell_curl": ([
        "Lie on a flat bench, dumbbells hanging down at your sides.",
        "Curl them up to your shoulders.",
        "Lower slowly.",
    ], "Keep your upper arms still."),
    "lying_t_bar_row": ([
        "Lie face down on the machine's pad and grip the handles.",
        "Row them up towards your chest.",
        "Lower slowly.",
    ], "Squeeze your shoulder blades."),
    "lying_triceps_press": ([
        "Lie on a bench holding a barbell above your chest.",
        "Bend your elbows to lower it towards your forehead.",
        "Straighten your arms.",
    ], "Keep your upper arms still."),
    "machine_bench_press": ([
        "Sit or lie in the machine with the handles at chest height.",
        "Press them away until your arms are straight.",
        "Return slowly.",
    ], "Keep your shoulder blades back."),
    "machine_bicep_curl": ([
        "Sit in the machine with your upper arms on the pad.",
        "Curl the handles up.",
        "Lower slowly.",
    ], "Keep your upper arms on the pad."),
    "machine_preacher_curls": ([
        "Sit at the machine with your upper arms on the pad.",
        "Curl the handles up.",
        "Lower slowly to straight arms.",
    ], "Keep your upper arms on the pad."),
    "machine_shoulder_military_press": ([
        "Sit in the machine with the handles at shoulder height.",
        "Press them up overhead.",
        "Lower slowly.",
    ], "Keep your back against the pad."),
    "machine_triceps_extension": ([
        "Sit in the machine with your upper arms on the pad.",
        "Straighten your arms against the handles.",
        "Return slowly.",
    ], "Only your forearms move."),
    "medicine_ball_chest_pass": ([
        "Stand facing a partner or wall holding a medicine ball at your chest.",
        "Push it away hard.",
        "Catch it and repeat.",
    ], "Step into the throw."),
    "medicine_ball_full_twist": ([
        "Stand back to back with a partner or side-on to a wall, holding a medicine ball.",
        "Turn to one side and pass the ball.",
        "Turn the other way to receive it.",
    ], "Turn from your waist."),
    "medicine_ball_scoop_throw": ([
        "Stand holding a medicine ball between your legs, knees bent.",
        "Drive up and throw it forward and up.",
        "Pick it up and reset.",
    ], "Throw with your legs."),
    "middle_back_shrug": ([
        "Lie face down on an incline bench holding two dumbbells hanging down.",
        "Squeeze your shoulder blades together without bending your arms.",
        "Relax slowly.",
    ], "Small movement."),
    "mixed_grip_chin": ([
        "Hang from a bar with one palm facing you and one facing away.",
        "Pull your chin over the bar.",
        "Lower slowly.",
    ], "Swap the grip each set."),
    "monster_walk": ([
        "Loop a band around your legs above your knees, knees slightly bent.",
        "Step forward and out to the side, one foot at a time.",
        "Keep walking, keeping the band tight.",
    ], "Keep your knees pushed out."),
    "moving_claw_series": ([
        "Stand tall.",
        "Drive one knee up, then sweep that foot back down and under you, like running.",
        "Switch legs and keep moving.",
    ], "Stay on the balls of your feet."),
    "muscle_snatch": ([
        "Hold a bar at your thighs with a wide grip.",
        "Pull it up fast and press it overhead without dropping under it.",
        "Lower it with control.",
    ], "Keep the bar close."),
    "muscle_up": ([
        "Hang from a bar.",
        "Pull up hard and lean forward to push yourself over the bar.",
        "Lower down slowly.",
    ], "Advanced."),
    "narrow_stance_hack_squats": ([
        "Stand in the hack squat machine with feet close together.",
        "Squat down.",
        "Push back up.",
    ], "Keep your heels down."),
    "narrow_stance_leg_press": ([
        "Sit in the leg press with feet close together.",
        "Lower the platform towards you.",
        "Push it away.",
    ], "Keep your lower back on the pad."),
    "narrow_stance_squats": ([
        "Set a bar on your upper back with feet close together.",
        "Squat down as low as you can with a flat back.",
        "Stand back up.",
    ], "Keep your heels down."),
    "natural_glute_ham_raise": ([
        "Kneel with your ankles held down.",
        "Lower your body forward slowly, as far as you can control.",
        "Push back up with your hands.",
    ], "Keep your hips straight."),
    "neck_press": ([
        "Lie on a bench with a wide grip on the bar.",
        "Lower the bar towards your neck.",
        "Press it back up.",
    ], "Use a light weight and a spotter."),
    "oblique_crunches": ([
        "Lie on your back with knees bent, hands behind your head.",
        "Curl up and turn one elbow towards the opposite knee.",
        "Lower and switch sides.",
    ], "Keep your neck relaxed."),
    "oblique_crunches_on_the_floor": ([
        "Lie on one side with knees bent.",
        "Crunch your top elbow towards your hip.",
        "Lower slowly. Do all reps, then switch.",
    ], "Small movement."),
    "olympic_squat": ([
        "Set a bar high on your upper back.",
        "Squat down as deep as you can, staying upright.",
        "Stand back up.",
    ], "Keep your chest up."),
    "one_arm_chin_up": ([
        "Hang from a bar with one hand.",
        "Pull your chin up to the bar.",
        "Lower slowly. Do all reps, then switch.",
    ], "Advanced."),
    "one_arm_dumbbell_bench_press": ([
        "Lie on a bench holding one dumbbell.",
        "Lower it to your chest.",
        "Press it up. Do all reps, then switch.",
    ], "Keep your hips level."),
    "one_arm_dumbbell_preacher_curl": ([
        "Sit at a preacher bench, one upper arm on the pad, holding a dumbbell.",
        "Curl it up.",
        "Lower slowly. Do all reps, then switch.",
    ], "Keep your arm on the pad."),
    "one_arm_dumbbell_row": ([
        "Put one hand and knee on a bench, holding a dumbbell in the other hand.",
        "Row the dumbbell up to your hip.",
        "Lower it slowly. Do all reps, then switch.",
    ], "Keep your back flat."),
    "one_arm_flat_bench_dumbbell_flye": ([
        "Lie on a bench holding one dumbbell above your chest.",
        "Lower it out to the side.",
        "Bring it back up. Do all reps, then switch.",
    ], "Keep a slight bend in your elbow."),
    "one_arm_floor_press": ([
        "Lie on the floor holding a barbell in one hand above your chest.",
        "Lower it until your elbow touches the floor.",
        "Press it up. Do all reps, then switch.",
    ], "Keep the bar level."),
    "one_arm_high_pulley_cable_side_bends": ([
        "Stand side-on to a high cable holding the handle overhead.",
        "Bend away from the cable.",
        "Come back up. Do all reps, then switch.",
    ], "Bend straight sideways."),
    "one_arm_incline_lateral_raise": ([
        "Lie on your side on an incline bench holding a dumbbell.",
        "Raise it up to point at the ceiling.",
        "Lower slowly. Do all reps, then switch.",
    ], "Keep a slight bend in your elbow."),
    "one_arm_kettlebell_clean": ([
        "Hold a kettlebell between your legs.",
        "Drive your hips forward and pull it to your shoulder.",
        "Lower it. Do all reps, then switch.",
    ], "Keep it close to your body."),
    "one_arm_kettlebell_clean_and_jerk": ([
        "Swing the kettlebell up so it rests at your shoulder.",
        "Dip and drive it overhead.",
        "Lower it. Do all reps, then switch.",
    ], "Use your legs."),
    "one_arm_kettlebell_floor_press": ([
        "Lie on the floor holding a kettlebell above your chest.",
        "Lower it until your elbow touches the floor.",
        "Press it back up. Do all reps, then switch.",
    ], "Keep your wrist straight."),
    "one_arm_kettlebell_jerk": ([
        "Hold a kettlebell at your shoulder.",
        "Dip, drive up and drop under it to lock your arm overhead.",
        "Lower it. Do all reps, then switch.",
    ], "Use your legs."),
    "one_arm_kettlebell_military_press_to_the_side": ([
        "Hold a kettlebell at your shoulder.",
        "Press it overhead while leaning slightly away.",
        "Lower it. Do all reps, then switch.",
    ], "Keep your eyes on the kettlebell."),
    "one_arm_kettlebell_para_press": ([
        "Hold a kettlebell at your shoulder, elbow pointing out.",
        "Press it overhead.",
        "Lower it. Do all reps, then switch.",
    ], "Keep your stomach tight."),
    "one_arm_kettlebell_push_press": ([
        "Hold a kettlebell at your shoulder.",
        "Dip your knees and drive it overhead.",
        "Lower it. Do all reps, then switch.",
    ], "Use your legs."),
    "one_arm_kettlebell_row": ([
        "Hinge forward holding a kettlebell in one hand.",
        "Row it to your hip.",
        "Lower it. Do all reps, then switch.",
    ], "Keep your back flat."),
    "one_arm_kettlebell_snatch": ([
        "Swing a kettlebell between your legs.",
        "Drive your hips forward and bring it overhead in one move.",
        "Lower it. Do all reps, then switch.",
    ], "Let it roll softly onto your forearm."),
    "one_arm_kettlebell_split_jerk": ([
        "Hold a kettlebell at your shoulder.",
        "Dip, drive and split your feet as you lock it overhead.",
        "Bring your feet together and lower. Switch sides.",
    ], "Use your legs."),
    "one_arm_kettlebell_split_snatch": ([
        "Swing a kettlebell between your legs.",
        "Snatch it overhead as you split your feet.",
        "Bring your feet together and lower. Switch sides.",
    ], "Advanced."),
    "one_arm_lat_pulldown": ([
        "Sit at a pulldown holding a handle in one hand.",
        "Pull it down to your side.",
        "Let it back up slowly. Do all reps, then switch.",
    ], "Lead with your elbow."),
    "one_arm_long_bar_row": ([
        "Stand over a barbell with one end anchored, holding the free end in one hand.",
        "Row it up to your side.",
        "Lower it. Do all reps, then switch.",
    ], "Keep your back flat."),
    "one_arm_medicine_ball_slam": ([
        "Hold a medicine ball overhead in one hand.",
        "Slam it down hard to the floor.",
        "Pick it up and repeat. Switch sides.",
    ], "Use your whole body."),
    "one_arm_open_palm_kettlebell_clean": ([
        "Hold a kettlebell between your legs.",
        "Drive your hips and let it float up, catching it with an open palm.",
        "Lower it. Do all reps, then switch.",
    ], "Advanced."),
    "one_arm_overhead_kettlebell_squats": ([
        "Hold a kettlebell overhead in one hand.",
        "Squat down, keeping the arm straight.",
        "Stand back up. Do all reps, then switch.",
    ], "Keep your eyes forward."),
    "one_arm_pronated_dumbbell_triceps_extension": ([
        "Lie on a bench holding a dumbbell above you, palm facing your feet.",
        "Bend your elbow to lower it across your body.",
        "Straighten your arm. Do all reps, then switch.",
    ], "Keep your upper arm still."),
    "one_arm_side_deadlift": ([
        "Stand beside a barbell and grip it in the middle with one hand.",
        "Lift it to standing.",
        "Lower it. Do all reps, then switch.",
    ], "Keep your back flat."),
    "one_arm_side_laterals": ([
        "Stand holding a dumbbell in one hand.",
        "Raise it out to the side to shoulder height.",
        "Lower slowly. Do all reps, then switch.",
    ], "No swinging."),
    "one_arm_supinated_dumbbell_triceps_extension": ([
        "Lie on a bench holding a dumbbell above you, palm facing your head.",
        "Bend your elbow to lower it.",
        "Straighten your arm. Do all reps, then switch.",
    ], "Keep your upper arm still."),
    "one_leg_barbell_squat": ([
        "Stand in front of a bench with a barbell on your back and one foot behind you on the bench.",
        "Squat on the front leg.",
        "Stand up. Do all reps, then switch.",
    ], "Keep your front knee over your foot."),
    "one_legged_cable_kickback": ([
        "Stand facing a low cable with the strap on one ankle.",
        "Kick that leg straight back.",
        "Return slowly. Do all reps, then switch.",
    ], "Squeeze your glutes."),
    "open_palm_kettlebell_clean": ([
        "Hold a kettlebell between your legs.",
        "Drive your hips and catch it on an open palm.",
        "Lower it with control.",
    ], "Advanced."),
    "otis_up": ([
        "Lie on your back holding a weight plate on your chest.",
        "Sit up and press the plate up at the top.",
        "Lower slowly.",
    ], "Keep your feet down."),
    "overhead_cable_curl": ([
        "Stand between two high cables holding a handle in each hand.",
        "Curl the handles towards your head.",
        "Return slowly.",
    ], "Keep your upper arms level."),
    "overhead_slam": ([
        "Hold a medicine ball overhead.",
        "Slam it down hard to the floor.",
        "Pick it up and repeat.",
    ], "Use your whole body."),
    "overhead_squat": ([
        "Hold a bar overhead with a wide grip.",
        "Squat down, keeping the bar above you.",
        "Stand back up.",
    ], "Keep your arms locked."),
    "pallof_press_with_rotation": ([
        "Stand side-on to a cable at chest height, holding the handle at your chest.",
        "Press it straight out, then turn away.",
        "Turn back and bring it in. Switch sides.",
    ], "Keep your hips square."),
    "palms_down_dumbbell_wrist_curl_over_a_bench": ([
        "Kneel by a bench, forearm on it and your hand past the edge, holding a dumbbell palm down.",
        "Lift the back of your hand up.",
        "Lower slowly. Do all reps, then switch arms.",
    ], "Only your wrist moves."),
    "palms_down_wrist_curl_over_a_bench": ([
        "Kneel by a bench, forearms on it and your hands past the edge, holding a barbell palms down.",
        "Lift the backs of your hands up.",
        "Lower slowly.",
    ], "Only your wrists move."),
    "palms_up_barbell_wrist_curl_over_a_bench": ([
        "Kneel by a bench, forearms on it and your hands past the edge, holding a barbell palms up.",
        "Curl your wrists up.",
        "Lower slowly.",
    ], "Only your wrists move."),
    "palms_up_dumbbell_wrist_curl_over_a_bench": ([
        "Kneel by a bench, forearm on it and your hand past the edge, holding a dumbbell palm up.",
        "Curl your wrist up.",
        "Lower slowly. Do all reps, then switch arms.",
    ], "Only your wrist moves."),
    "parallel_bar_dip": ([
        "Hold yourself up on dip bars with straight arms.",
        "Bend your elbows to lower yourself.",
        "Push back up.",
    ], "Stop when your shoulders are level with your elbows."),
    "physioball_hip_bridge": ([
        "Lie with your upper back on an exercise ball, feet flat.",
        "Lift your hips until your body is straight.",
        "Lower slowly.",
    ], "Squeeze your glutes."),
    "pin_presses": ([
        "Set the pins at chest level and lie under the bar.",
        "Press the bar off the pins.",
        "Lower it back to the pins.",
    ], "Keep your shoulder blades back."),
    "plate_pinch": ([
        "Pinch two weight plates together, smooth sides out, with your fingers and thumb.",
        "Hold them at your side with a straight arm.",
        "Hold for the time set, then switch hands.",
    ], "Squeeze hard with your fingers."),
    "plate_twist": ([
        "Sit with knees bent, holding a weight plate at your chest, and lean back a little.",
        "Turn your shoulders to one side, then the other.",
        "Keep going.",
    ], "Turn from your waist."),
    "platform_hamstring_slides": ([
        "Lie on your back with heels on sliders and hips lifted.",
        "Slide your heels out until your legs are almost straight.",
        "Pull them back in.",
    ], "Keep your hips up."),
    "plie_dumbbell_squat": ([
        "Stand with feet wide and toes turned out, holding one dumbbell between your legs.",
        "Squat straight down.",
        "Stand back up.",
    ], "Keep your knees in line with your toes."),
    "plyo_kettlebell_pushups": ([
        "Get into a push-up position with one hand on a kettlebell.",
        "Push up hard and switch hands over the kettlebell in the air.",
        "Land softly and repeat.",
    ], "Advanced."),
    "plyo_push_up": ([
        "Get into a push-up position.",
        "Lower down, then push up hard so your hands leave the floor.",
        "Land softly and go into the next one.",
    ], "Land with soft elbows."),
    "power_clean": ([
        "Stand with the bar over your feet, grip just outside your legs.",
        "Pull it up fast and catch it on your shoulders without squatting low.",
        "Stand tall.",
    ], "Keep the bar close."),
    "power_clean_from_blocks": ([
        "Set the bar on blocks at knee height.",
        "Pull it up fast and catch it on your shoulders.",
        "Stand tall and put it back.",
    ], "Keep the bar close."),
    "power_jerk": ([
        "Hold a bar on the front of your shoulders.",
        "Dip and drive it overhead, catching it with bent knees.",
        "Stand tall, then lower the bar.",
    ], "Use your legs."),
    "power_partials": ([
        "Stand holding two dumbbells at your sides.",
        "Raise them out to the sides just past shoulder height, fast.",
        "Lower them a little and repeat.",
    ], "Short, quick reps."),
    "power_snatch": ([
        "Stand with a wide grip on the bar.",
        "Pull it up fast and catch it overhead with straight arms, knees bent.",
        "Stand tall.",
    ], "Learn it with a coach."),
    "power_snatch_from_blocks": ([
        "Set the bar on blocks at knee height, wide grip.",
        "Pull it up fast and catch it overhead.",
        "Stand tall.",
    ], "Keep the bar close."),
    "power_stairs": ([
        "Stand facing a set of boxes or stairs.",
        "Jump or step up each one powerfully.",
        "Walk back down and repeat.",
    ], "Drive with your legs."),
    "preacher_curl": ([
        "Sit at a preacher bench, upper arms on the pad, holding a barbell.",
        "Curl it up.",
        "Lower slowly to straight arms.",
    ], "Keep your arms on the pad."),
    "preacher_hammer_dumbbell_curl": ([
        "Sit at a preacher bench holding dumbbells, palms facing in.",
        "Curl them up.",
        "Lower slowly.",
    ], "Keep your arms on the pad."),
    "press_sit_up": ([
        "Lie on a bench holding a light barbell on your chest.",
        "Sit up and press the bar up as you rise.",
        "Lower slowly.",
    ], "Use a light weight."),
    "prone_manual_hamstring": ([
        "Lie face down while a partner holds your ankle.",
        "Curl your heel towards your bottom against their push.",
        "Lower slowly. Switch legs.",
    ], "Your partner sets the effort."),
    "pull_through": ([
        "Face away from a low cable, holding a rope between your legs.",
        "Push your hips back, then drive them forward to stand tall.",
        "Reset and go again.",
    ], "Squeeze your glutes at the top."),
    "pullups": ([
        "Hang from a bar with hands a little wider than shoulders, palms away.",
        "Pull your chin over the bar.",
        "Lower slowly to straight arms.",
    ], "Keep your shoulders down."),
    "push_press_behind_the_neck": ([
        "Hold a bar on your upper back.",
        "Dip your knees and drive it overhead.",
        "Lower it back.",
    ], "Use a light weight."),
    "push_up_to_side_plank": ([
        "Do a push-up.",
        "At the top, turn to one side and lift that arm to the ceiling.",
        "Return and repeat on the other side.",
    ], "Keep your hips up."),
    "push_up_wide": ([
        "Get into a push-up position with hands wide.",
        "Lower your chest to the floor.",
        "Push back up.",
    ], "Keep your body straight."),
    "push_ups_close_triceps_position": ([
        "Get into a push-up position with hands close under your chest.",
        "Lower your chest to your hands.",
        "Push back up.",
    ], "Keep your elbows close."),
    "push_ups_with_feet_elevated": ([
        "Get into a push-up position with feet on a bench.",
        "Lower your chest to the floor.",
        "Push back up.",
    ], "Keep your body straight."),
    "push_ups_with_feet_on_an_exercise_ball": ([
        "Get into a push-up position with your shins on an exercise ball.",
        "Lower your chest.",
        "Push back up.",
    ], "Keep your body straight."),
    "pushups": ([
        "Get into a push-up position, hands under your shoulders.",
        "Lower your chest to the floor.",
        "Push back up.",
    ], "Keep your body in one line."),
    "pushups_close_and_wide_hand_positions": ([
        "Do a push-up with hands close together.",
        "Then do one with hands wide.",
        "Keep alternating.",
    ], "Keep your body straight."),
    "quick_leap": ([
        "Stand in front of a box.",
        "Jump onto it, then jump off and back up quickly.",
        "Keep going.",
    ], "Land softly."),
    "rack_delivery": ([
        "Hold the bar on the front of your shoulders.",
        "Practise dropping into the catch position.",
        "Stand back up.",
    ], "Elbows high."),
    "rack_pull_with_bands": ([
        "Set the bar on pins near your knees with bands attached.",
        "Lift it to standing.",
        "Lower it to the pins.",
    ], "Keep your back flat."),
    "rack_pulls": ([
        "Set the bar on pins near your knees.",
        "Lift it to standing.",
        "Lower it to the pins.",
    ], "Keep your back flat."),
    "return_push_from_stance": ([
        "Stand facing a partner or wall holding a medicine ball.",
        "Push it away hard and get back into position to catch it.",
        "Reset and go again.",
    ], "Stay ready."),
    "reverse_band_bench_press": ([
        "Set up bands hanging from the top of the rack to the bar.",
        "Lower the bar to your chest.",
        "Press it back up.",
    ], "The bands help at the bottom."),
    "reverse_band_box_squat": ([
        "Set up bands hanging from the top of the rack to the bar.",
        "Sit back onto the box.",
        "Stand back up.",
    ], "The bands help at the bottom."),
    "reverse_band_deadlift": ([
        "Set up bands hanging from the top of the rack to the bar.",
        "Lift the bar.",
        "Lower it with control.",
    ], "The bands help at the bottom."),
    "reverse_band_power_squat": ([
        "Set up bands hanging from the top of the rack to the bar.",
        "Squat down.",
        "Stand back up.",
    ], "The bands help at the bottom."),
    "reverse_band_sumo_deadlift": ([
        "Set up bands from the top of the rack, feet wide.",
        "Lift the bar.",
        "Lower it with control.",
    ], "Keep your knees out."),
    "reverse_barbell_curl": ([
        "Hold a barbell palms down at your thighs.",
        "Curl it up.",
        "Lower slowly.",
    ], "Keep your wrists straight."),
    "reverse_barbell_preacher_curls": ([
        "Sit at a preacher bench holding a barbell palms down.",
        "Curl it up.",
        "Lower slowly.",
    ], "Keep your wrists straight."),
    "reverse_cable_curl": ([
        "Hold a low cable bar palms down.",
        "Curl it up.",
        "Lower slowly.",
    ], "Keep your elbows still."),
    "reverse_flyes": ([
        "Hinge forward holding two dumbbells.",
        "Raise them out to the sides.",
        "Lower slowly.",
    ], "Squeeze your shoulder blades."),
    "reverse_flyes_with_external_rotation": ([
        "Hinge forward holding two dumbbells.",
        "Raise them out and rotate them so your thumbs point up.",
        "Lower slowly.",
    ], "Light weights."),
    "reverse_grip_bent_over_rows": ([
        "Hinge forward holding a barbell, palms facing forward.",
        "Row it to your stomach.",
        "Lower slowly.",
    ], "Keep your back flat."),
    "reverse_grip_triceps_pushdown": ([
        "Hold a high cable bar palms up.",
        "Push it down until your arms are straight.",
        "Return slowly.",
    ], "Keep your elbows by your sides."),
    "reverse_hyperextension": ([
        "Lie face down on the machine with your hips at the edge.",
        "Lift your legs up behind you.",
        "Lower slowly.",
    ], "Don't swing."),
    "reverse_machine_flyes": ([
        "Sit facing the machine holding the handles.",
        "Pull your arms out and back.",
        "Return slowly.",
    ], "Squeeze your shoulder blades."),
    "reverse_plate_curls": ([
        "Hold a weight plate with both hands palms down.",
        "Curl it up.",
        "Lower slowly.",
    ], "Keep your elbows still."),
    "reverse_triceps_bench_press": ([
        "Lie on a bench holding a barbell, palms facing your head.",
        "Lower it to your chest.",
        "Press it up.",
    ], "Use a spotter."),
    "rickshaw_carry": ([
        "Stand in the frame and pick up the handles.",
        "Walk forward quickly.",
        "Keep going for the distance set.",
    ], "Stand tall."),
    "rickshaw_deadlift": ([
        "Stand in the frame.",
        "Lift the handles to standing.",
        "Lower with control.",
    ], "Keep your back flat."),
    "ring_dips": ([
        "Hold yourself up on rings with straight arms.",
        "Lower yourself.",
        "Push back up.",
    ], "Keep the rings close."),
    "rocket_jump": ([
        "Squat down with arms at your sides.",
        "Jump up as high as you can, reaching overhead.",
        "Land softly and repeat.",
    ], "Land with soft knees."),
    "rocking_standing_calf_raise": ([
        "Stand with a barbell on your back.",
        "Rise onto your toes, then rock back onto your heels.",
        "Keep going.",
    ], "Stay tall."),
    "rocky_pull_ups_pulldowns": ([
        "Hang from a bar or sit at a pulldown with a wide grip.",
        "Pull up to the front, then the next rep behind your head.",
        "Alternate.",
    ], "Only go behind if it feels okay."),
    "romanian_deadlift_from_deficit": ([
        "Stand on a low platform holding a bar.",
        "Push your hips back and lower the bar down your legs.",
        "Stand back up.",
    ], "Keep your back flat."),
    "rope_climb": ([
        "Hold the rope with both hands.",
        "Climb using your arms and legs.",
        "Climb down with control.",
    ], "Use your legs to help."),
    "rope_crunch": ([
        "Kneel in front of a high cable holding a rope by your head.",
        "Crunch down towards your knees.",
        "Come back up slowly.",
    ], "Move from your stomach."),
    "rope_straight_arm_pulldown": ([
        "Stand facing a high cable holding a rope with straight arms.",
        "Pull it down to your thighs.",
        "Let it back up slowly.",
    ], "Keep your arms straight."),
    "sandbag_load": ([
        "Pick up the sandbag from the floor.",
        "Lift it to your chest.",
        "Load it onto the platform.",
    ], "Keep it close."),
    "scapular_pull_up": ([
        "Hang from a bar with straight arms.",
        "Pull your shoulders down without bending your arms.",
        "Relax back.",
    ], "Small movement."),
    "scissors_jump": ([
        "Stand in a lunge.",
        "Jump up and switch legs in the air.",
        "Land in a lunge and repeat.",
    ], "Land softly."),
    "seated_band_hamstring_curl": ([
        "Sit with a band around your ankle, anchored in front.",
        "Curl your heel back under the chair.",
        "Return slowly. Switch legs.",
    ], "Keep your thigh still."),
    "seated_barbell_military_press": ([
        "Sit on a bench holding a bar at your collarbone.",
        "Press it overhead.",
        "Lower it back.",
    ], "Keep your back straight."),
    "seated_barbell_twist": ([
        "Sit with a light bar on your upper back.",
        "Turn your shoulders to one side, then the other.",
        "Keep going.",
    ], "Turn slowly."),
    "seated_bent_over_one_arm_dumbbell_triceps_extension": ([
        "Sit leaning forward with one elbow bent at your side, holding a dumbbell.",
        "Straighten your arm back.",
        "Return. Do all reps, then switch.",
    ], "Keep your upper arm still."),
    "seated_bent_over_rear_delt_raise": ([
        "Sit on the end of a bench, leaning forward, dumbbells by your feet.",
        "Raise them out to the sides.",
        "Lower slowly.",
    ], "Lift with the back of your shoulders."),
    "seated_bent_over_two_arm_dumbbell_triceps_extension": ([
        "Sit leaning forward, elbows at your sides, holding two dumbbells.",
        "Straighten your arms back.",
        "Return slowly.",
    ], "Keep your upper arms still."),
    "seated_cable_rows": ([
        "Sit at a low cable with feet braced, holding the handle.",
        "Pull it to your stomach.",
        "Let it back slowly.",
    ], "Squeeze your shoulder blades."),
    "seated_cable_shoulder_press": ([
        "Sit between two low cables, handles at shoulder height.",
        "Press them overhead.",
        "Lower slowly.",
    ], "Keep your back straight."),
    "seated_calf_raise": ([
        "Sit in the machine with the pad on your knees.",
        "Raise your heels.",
        "Lower slowly.",
    ], "Pause at the top."),
    "seated_close_grip_concentration_barbell_curl": ([
        "Sit with your elbows on your thighs, holding a short bar close.",
        "Curl it up.",
        "Lower slowly.",
    ], "Keep your arms still."),
    "seated_dumbbell_curl": ([
        "Sit holding two dumbbells at your sides.",
        "Curl them up.",
        "Lower slowly.",
    ], "No swinging."),
    "seated_dumbbell_inner_biceps_curl": ([
        "Sit holding two dumbbells, palms out.",
        "Curl them up and out.",
        "Lower slowly.",
    ], "Keep your elbows close."),
    "seated_dumbbell_palms_down_wrist_curl": ([
        "Sit with your forearms on your thighs and your hands past your knees, holding dumbbells palms down.",
        "Lift your wrists.",
        "Lower slowly.",
    ], "Only your wrists move."),
    "seated_dumbbell_palms_up_wrist_curl": ([
        "Sit with your forearms on your thighs and your hands past your knees, holding dumbbells palms up.",
        "Curl your wrists up.",
        "Lower slowly.",
    ], "Only your wrists move."),
    "seated_dumbbell_press": ([
        "Sit holding two dumbbells at your shoulders.",
        "Press them overhead.",
        "Lower slowly.",
    ], "Keep your back against the bench."),
    "seated_flat_bench_leg_pull_in": ([
        "Sit on a bench, hands behind you, legs straight.",
        "Pull your knees in.",
        "Straighten your legs.",
    ], "Lean back a little."),
    "seated_good_mornings": ([
        "Sit on a bench with a bar on your back.",
        "Lean forward with a flat back.",
        "Sit back up.",
    ], "Keep your back flat."),
    "seated_head_harness_neck_resistance": ([
        "Sit with a light weight on a head harness.",
        "Lift your head up.",
        "Lower slowly.",
    ], "Use a very light weight."),
    "seated_leg_curl": ([
        "Sit in the machine with the pad behind your ankles.",
        "Curl your heels under you.",
        "Return slowly.",
    ], "Pause at the bottom."),
    "seated_leg_tucks": ([
        "Sit on the floor, hands behind you, legs straight.",
        "Pull your knees in.",
        "Straighten your legs.",
    ], "Lean back a little."),
    "seated_one_arm_cable_pulley_rows": ([
        "Sit at a low cable holding one handle.",
        "Row it to your side.",
        "Return slowly. Do all reps, then switch.",
    ], "Don't twist."),
    "seated_one_arm_dumbbell_palms_down_wrist_curl": ([
        "Sit with one forearm on your thigh and your hand past your knee, holding a dumbbell palm down.",
        "Lift your wrist.",
        "Lower. Do all reps, then switch.",
    ], "Only your wrist moves."),
    "seated_one_arm_dumbbell_palms_up_wrist_curl": ([
        "Sit with one forearm on your thigh and your hand past your knee, holding a dumbbell palm up.",
        "Curl your wrist.",
        "Lower. Do all reps, then switch.",
    ], "Only your wrist moves."),
    "seated_palm_up_barbell_wrist_curl": ([
        "Sit with your forearms on your thighs and your hands past your knees, holding a barbell palms up.",
        "Curl your wrists up.",
        "Lower slowly.",
    ], "Only your wrists move."),
    "seated_palms_down_barbell_wrist_curl": ([
        "Sit with your forearms on your thighs and your hands past your knees, holding a barbell palms down.",
        "Lift your wrists.",
        "Lower slowly.",
    ], "Only your wrists move."),
    "seated_side_lateral_raise": ([
        "Sit holding two dumbbells at your sides.",
        "Raise them out to shoulder height.",
        "Lower slowly.",
    ], "Slight bend in your elbows."),
    "seated_triceps_press": ([
        "Sit holding one dumbbell overhead with both hands.",
        "Lower it behind your head.",
        "Straighten your arms.",
    ], "Keep your elbows up."),
    "seated_two_arm_palms_up_low_pulley_wrist_curl": ([
        "Sit at a low cable with your forearms on your thighs and your hands past your knees, holding a bar palms up.",
        "Curl your wrists up.",
        "Lower slowly.",
    ], "Only your wrists move."),
    "see_saw_press_alternating_side_press": ([
        "Stand holding two dumbbells at your shoulders.",
        "Press one up as the other comes down.",
        "Keep alternating.",
    ], "Keep your stomach tight."),
    "shotgun_row": ([
        "Stand side-on to a low cable holding the handle in one hand, arm straight.",
        "Row it back to your side, turning your palm up as you pull.",
        "Return slowly. Do all reps, then switch.",
    ], "Don't twist your body."),
    "shoulder_press_with_bands": ([
        "Stand on a band holding the ends at your shoulders.",
        "Press them overhead.",
        "Lower slowly.",
    ], "Keep your stomach tight."),
    "side_hop_sprint": ([
        "Stand beside a cone or line.",
        "Hop side to side over it a few times, then sprint forward.",
        "Walk back and repeat.",
    ], "Stay light on your feet."),
    "side_lateral_raise": ([
        "Stand holding two dumbbells at your sides.",
        "Raise them out to the sides to shoulder height.",
        "Lower slowly.",
    ], "Lead with your elbows; no swinging."),
    "side_laterals_to_front_raise": ([
        "Stand holding two dumbbells.",
        "Raise them out to the sides, bring them round to the front at shoulder height, then lower.",
        "Reverse the next rep.",
    ], "Light weights."),
    "side_standing_long_jump": ([
        "Stand side-on.",
        "Jump as far as you can sideways.",
        "Land softly and reset.",
    ], "Swing your arms."),
    "side_to_side_box_shuffle": ([
        "Stand with one foot on a low box.",
        "Hop across so the other foot lands on the box.",
        "Keep shuffling side to side.",
    ], "Stay light on your feet."),
    "side_to_side_chins": ([
        "Hang from a bar with a wide grip.",
        "Pull up towards one hand, lower, then pull towards the other.",
        "Keep alternating.",
    ], "Advanced."),
    "single_arm_cable_crossover": ([
        "Stand side-on to a high cable holding the handle with the near hand.",
        "Pull it down and across your body.",
        "Return slowly. Do all reps, then switch.",
    ], "Slight bend in your elbow."),
    "single_arm_linear_jammer": ([
        "Hold the end of a landmine bar at one shoulder in a squat.",
        "Stand and press the bar forward.",
        "Lower back. Do all reps, then switch.",
    ], "Push from your legs."),
    "single_arm_push_up": ([
        "Get into a push-up position with feet wide and one hand behind your back.",
        "Lower your chest with one arm.",
        "Push back up. Switch arms.",
    ], "Advanced."),
    "single_cone_sprint_drill": ([
        "Stand a few metres from a cone.",
        "Sprint to it, go round it and sprint back.",
        "Rest and repeat.",
    ], "Stay low when you turn."),
    "single_dumbbell_raise": ([
        "Stand holding one dumbbell with both hands at your thighs.",
        "Raise it forward to shoulder height.",
        "Lower slowly.",
    ], "No swinging."),
    "single_leg_butt_kick": ([
        "Stand tall.",
        "Jog in place kicking one heel to your bottom each step.",
        "Keep going.",
    ], "Stay on the balls of your feet."),
    "single_leg_glute_bridge": ([
        "Lie on your back, one knee bent and the other leg straight.",
        "Push through the bent leg's heel to lift your hips.",
        "Lower slowly. Do all reps, then switch.",
    ], "Keep your hips level."),
    "single_leg_high_box_squat": ([
        "Stand on one leg on a high box, the other leg hanging off.",
        "Squat down on the standing leg.",
        "Stand back up. Do all reps, then switch.",
    ], "Keep your knee over your foot."),
    "single_leg_hop_progression": ([
        "Stand on one leg.",
        "Hop forward a short way and land on the same leg.",
        "Keep hopping. Switch legs.",
    ], "Land softly."),
    "single_leg_lateral_hop": ([
        "Stand on one leg.",
        "Hop sideways and land on the same leg.",
        "Hop back. Switch legs.",
    ], "Land softly."),
    "single_leg_leg_extension": ([
        "Sit in the machine with one shin behind the pad.",
        "Straighten that leg.",
        "Lower slowly. Do all reps, then switch.",
    ], "Pause at the top."),
    "single_leg_push_off": ([
        "Stand with one foot on a low box.",
        "Push off it to jump straight up.",
        "Land with the same foot on the box. Switch legs.",
    ], "Land softly."),
    "single_leg_stride_jump": ([
        "Stand with one foot on a low box.",
        "Push off that foot to jump up.",
        "Land with the same foot on the box. Switch legs.",
    ], "Drive your arms up."),
    "sit_up": ([
        "Lie on your back with knees bent and feet flat.",
        "Sit all the way up.",
        "Lower back slowly.",
    ], "Don't pull on your neck."),
    "sled_drag_harness": ([
        "Clip the sled to a harness and face away from it.",
        "Walk or run forward, leaning in.",
        "Keep going for the distance set.",
    ], "Drive with your legs."),
    "sled_overhead_backward_walk": ([
        "Hold the sled straps overhead, facing the sled.",
        "Walk backwards.",
        "Keep going for the distance set.",
    ], "Keep your arms straight."),
    "sled_overhead_triceps_extension": ([
        "Face away from the sled holding the straps behind your head.",
        "Straighten your arms forward, then step forward.",
        "Keep going.",
    ], "Keep your elbows up."),
    "sled_push": ([
        "Hold the sled handles with straight arms, body leaning in.",
        "Drive it forward with short, powerful steps.",
        "Keep going for the distance set.",
    ], "Keep your back flat."),
    "sled_reverse_flye": ([
        "Face the sled holding the straps with straight arms.",
        "Pull your arms out to the sides and step back.",
        "Keep going.",
    ], "Squeeze your shoulder blades."),
    "sled_row": ([
        "Face the sled holding the straps.",
        "Row them to your ribs and step back.",
        "Keep going.",
    ], "Keep your back flat."),
    "sledgehammer_swings": ([
        "Stand in front of a tyre holding a sledgehammer.",
        "Swing it up and over, bringing it down onto the tyre.",
        "Repeat, switching hands.",
    ], "Slide your top hand down as you swing."),
    "smith_incline_shoulder_raise": ([
        "Lie on an incline bench under the Smith bar with straight arms.",
        "Push the bar higher by reaching your shoulders forward.",
        "Let them sink back.",
    ], "Only your shoulders move."),
    "smith_machine_behind_the_back_shrug": ([
        "Stand in front of the Smith bar holding it behind you.",
        "Lift your shoulders up.",
        "Lower slowly.",
    ], "Straight up and down."),
    "smith_machine_bench_press": ([
        "Lie under the Smith bar.",
        "Lower it to your chest.",
        "Press it up.",
    ], "Keep your shoulder blades back."),
    "smith_machine_bent_over_row": ([
        "Hinge forward holding the Smith bar.",
        "Row it to your stomach.",
        "Lower slowly.",
    ], "Keep your back flat."),
    "smith_machine_calf_raise": ([
        "Stand on a step under the Smith bar, bar on your back.",
        "Raise your heels.",
        "Lower slowly.",
    ], "Pause at the top."),
    "smith_machine_close_grip_bench_press": ([
        "Lie under the Smith bar with a close grip.",
        "Lower it to your lower chest.",
        "Press it up.",
    ], "Keep your elbows close."),
    "smith_machine_decline_press": ([
        "Lie on a decline bench under the Smith bar.",
        "Lower it to your lower chest.",
        "Press it up.",
    ], "Keep your shoulder blades back."),
    "smith_machine_hang_power_clean": ([
        "Hold the Smith bar at your thighs.",
        "Drive up and pull it to your shoulders.",
        "Lower it with control.",
    ], "Use your hips."),
    "smith_machine_hip_raise": ([
        "Lie on your back with your legs under the Smith bar.",
        "Lift your hips to push the bar up.",
        "Lower slowly.",
    ], "Squeeze your glutes."),
    "smith_machine_incline_bench_press": ([
        "Lie on an incline bench under the Smith bar.",
        "Lower it to your upper chest.",
        "Press it up.",
    ], "Keep your shoulder blades back."),
    "smith_machine_leg_press": ([
        "Lie under the Smith bar with your feet on it.",
        "Lower it by bending your knees.",
        "Press it up.",
    ], "Keep your lower back down."),
    "smith_machine_one_arm_upright_row": ([
        "Stand at the Smith bar holding it with one hand.",
        "Pull it up towards your chin.",
        "Lower. Do all reps, then switch.",
    ], "Elbow leads."),
    "smith_machine_overhead_shoulder_press": ([
        "Sit under the Smith bar holding it at shoulder height.",
        "Press it up.",
        "Lower slowly.",
    ], "Keep your back straight."),
    "smith_machine_pistol_squat": ([
        "Stand on one leg holding the Smith bar for support.",
        "Squat down on that leg.",
        "Stand up. Do all reps, then switch.",
    ], "Advanced."),
    "smith_machine_reverse_calf_raises": ([
        "Stand with heels on a step under the Smith bar.",
        "Lift your toes up.",
        "Lower slowly.",
    ], "Works the front of your shins."),
    "smith_machine_squat": ([
        "Stand under the Smith bar, feet a little forward.",
        "Squat down.",
        "Stand back up.",
    ], "Keep your chest up."),
    "smith_machine_stiff_legged_deadlift": ([
        "Hold the Smith bar at your thighs.",
        "Push your hips back and lower the bar.",
        "Stand back up.",
    ], "Keep your back flat."),
    "smith_machine_upright_row": ([
        "Hold the Smith bar at your thighs.",
        "Pull it up towards your chin.",
        "Lower slowly.",
    ], "Stop at chest height if it pinches."),
    "smith_single_leg_split_squat": ([
        "Stand in a split stance under the Smith bar.",
        "Lower your back knee towards the floor.",
        "Push up. Do all reps, then switch.",
    ], "Keep your front knee over your foot."),
    "snatch": ([
        "Stand with a wide grip on the bar.",
        "Pull it from the floor and catch it overhead in a squat.",
        "Stand tall.",
    ], "Learn it with a coach."),
    "snatch_balance": ([
        "Hold a bar on your back with a wide grip.",
        "Drop into a squat while pushing the bar overhead.",
        "Stand back up.",
    ], "Advanced."),
    "snatch_deadlift": ([
        "Set up with a wide grip.",
        "Lift the bar to standing.",
        "Lower it with control.",
    ], "Keep your back flat."),
    "snatch_from_blocks": ([
        "Set the bar on blocks with a wide grip.",
        "Pull it up and catch it overhead.",
        "Stand tall.",
    ], "Keep the bar close."),
    "snatch_pull": ([
        "Set up with a wide grip.",
        "Pull the bar up fast, finishing on your toes.",
        "Lower it with control.",
    ], "Extend your hips fully."),
    "snatch_shrug": ([
        "Hold the bar at your thighs with a wide grip.",
        "Shrug up fast onto your toes.",
        "Lower back down.",
    ], "Keep your arms straight."),
    "speed_band_overhead_triceps": ([
        "Anchor a band low behind you and hold it behind your head.",
        "Straighten your arms fast.",
        "Return slowly.",
    ], "Keep your elbows up."),
    "speed_box_squat": ([
        "Set up a box squat with a light weight.",
        "Sit on the box, then stand up fast.",
        "Reset and go again.",
    ], "Move fast."),
    "speed_squats": ([
        "Set up a squat with a light weight.",
        "Squat down and stand up fast.",
        "Reset and go again.",
    ], "Move fast."),
    "spell_caster": ([
        "Hold two dumbbells at one hip.",
        "Swing them across your body to the other side.",
        "Repeat. Switch sides.",
    ], "Turn from your waist."),
    "spider_crawl": ([
        "Get into a push-up position.",
        "Crawl forward, bringing each knee up towards the elbow.",
        "Keep going.",
    ], "Stay low."),
    "spider_curl": ([
        "Lie face down on an incline bench holding a bar below you.",
        "Curl it up.",
        "Lower slowly.",
    ], "Keep your arms hanging straight down."),
    "split_clean": ([
        "Set up for a clean.",
        "Pull the bar up fast and catch it on your shoulders with your feet split.",
        "Bring your feet together.",
    ], "Advanced."),
    "split_jerk": ([
        "Take a bar from a rack, resting on the front of your shoulders.",
        "Bend your knees a little, then drive the bar overhead as one foot jumps forward and the other back.",
        "Keep the bar up as you bring the front foot back, then the back foot in. Lower the bar to your shoulders.",
    ], "Use your legs."),
    "split_jump": ([
        "Stand in a lunge.",
        "Jump up and switch legs in the air.",
        "Land softly and repeat.",
    ], "Land with bent knees."),
    "split_snatch": ([
        "Set up for a snatch.",
        "Pull and catch the bar overhead with your feet split.",
        "Bring your feet together.",
    ], "Advanced."),
    "split_squat_with_dumbbells": ([
        "Stand in a split stance holding two dumbbells.",
        "Lower your back knee towards the floor.",
        "Push up. Do all reps, then switch.",
    ], "Keep your front knee over your foot."),
    "squat_jerk": ([
        "Hold a bar on the front of your shoulders.",
        "Dip and drive it overhead, catching it in a squat.",
        "Stand back up.",
    ], "Advanced."),
    "squat_with_bands": ([
        "Set up a squat with bands attached to the bar.",
        "Squat down.",
        "Stand back up.",
    ], "It gets harder near the top."),
    "squat_with_chains": ([
        "Set up a squat with chains on the bar.",
        "Squat down.",
        "Stand back up.",
    ], "Keep your back flat."),
    "squat_with_plate_movers": ([
        "Set up a squat with weights hanging from bands.",
        "Squat down.",
        "Stand back up.",
    ], "Keep your balance."),
    "squats_with_bands": ([
        "Stand on a band with the ends at your shoulders.",
        "Squat down.",
        "Stand back up.",
    ], "Keep your chest up."),
    "standing_alternating_dumbbell_press": ([
        "Stand holding two dumbbells at your shoulders.",
        "Press one up.",
        "Lower it and press the other.",
    ], "Don't lean back."),
    "standing_barbell_calf_raise": ([
        "Stand with a barbell on your upper back.",
        "Raise your heels.",
        "Lower slowly.",
    ], "Pause at the top."),
    "standing_barbell_press_behind_neck": ([
        "Stand with a bar on your upper back.",
        "Press it overhead.",
        "Lower it behind your neck.",
    ], "Light weight; only if it feels fine."),
    "standing_bent_over_one_arm_dumbbell_triceps_extension": ([
        "Hinge forward holding a dumbbell, elbow bent at your side.",
        "Straighten your arm back.",
        "Return. Do all reps, then switch.",
    ], "Keep your upper arm still."),
    "standing_bent_over_two_arm_dumbbell_triceps_extension": ([
        "Hinge forward holding two dumbbells, elbows at your sides.",
        "Straighten your arms back.",
        "Return slowly.",
    ], "Keep your upper arms still."),
    "standing_biceps_cable_curl": ([
        "Stand facing a low cable holding a bar.",
        "Curl it up.",
        "Lower slowly.",
    ], "Keep your elbows still."),
    "standing_bradford_press": ([
        "Stand holding a bar at your collarbone.",
        "Press it over your head and lower behind, then back to the front.",
        "Keep alternating.",
    ], "Light weight."),
    "standing_cable_chest_press": ([
        "Stand facing away from two cables at chest height.",
        "Press the handles forward.",
        "Return slowly.",
    ], "Keep your shoulders down."),
    "standing_cable_lift": ([
        "Stand side-on to a low cable holding the handle with both hands.",
        "Pull it up and across your body to above your far shoulder.",
        "Return. Do all reps, then switch.",
    ], "Turn from your waist."),
    "standing_cable_wood_chop": ([
        "Stand side-on to a high cable holding the handle with both hands.",
        "Pull it down and across to your far hip.",
        "Return. Do all reps, then switch.",
    ], "Turn from your waist."),
    "standing_calf_raises": ([
        "Stand in the machine with the pads on your shoulders.",
        "Raise your heels.",
        "Lower slowly.",
    ], "Pause at the top."),
    "standing_concentration_curl": ([
        "Bend forward holding a dumbbell with your arm hanging down.",
        "Curl it up.",
        "Lower. Do all reps, then switch.",
    ], "Keep your upper arm still."),
    "standing_dumbbell_calf_raise": ([
        "Stand holding two dumbbells.",
        "Raise your heels.",
        "Lower slowly.",
    ], "Pause at the top."),
    "standing_dumbbell_press": ([
        "Stand holding two dumbbells at your shoulders.",
        "Press them overhead.",
        "Lower slowly.",
    ], "Don't lean back."),
    "standing_dumbbell_reverse_curl": ([
        "Stand holding two dumbbells palms down.",
        "Curl them up.",
        "Lower slowly.",
    ], "Keep your wrists straight."),
    "standing_dumbbell_straight_arm_front_delt_raise_above_head": ([
        "Stand holding two dumbbells at your thighs.",
        "Raise them in front of you all the way overhead with straight arms.",
        "Lower slowly.",
    ], "Light weights."),
    "standing_dumbbell_triceps_extension": ([
        "Stand holding one dumbbell overhead with both hands.",
        "Lower it behind your head.",
        "Straighten your arms.",
    ], "Keep your elbows up."),
    "standing_dumbbell_upright_row": ([
        "Stand holding two dumbbells in front of your thighs.",
        "Pull them up towards your chin.",
        "Lower slowly.",
    ], "Stop at chest height if it pinches."),
    "standing_front_barbell_raise_over_head": ([
        "Stand holding a barbell at your thighs.",
        "Raise it overhead with straight arms.",
        "Lower slowly.",
    ], "Light weight."),
    "standing_inner_biceps_curl": ([
        "Stand holding two dumbbells, palms out.",
        "Curl them up and out.",
        "Lower slowly.",
    ], "Keep your elbows close."),
    "standing_leg_curl": ([
        "Stand in the machine with the pad behind one ankle.",
        "Curl that heel up towards your bottom.",
        "Lower slowly. Do all reps, then switch.",
    ], "Keep your thigh still."),
    "standing_long_jump": ([
        "Stand with feet hip width.",
        "Swing your arms and jump forward as far as you can.",
        "Land softly on both feet and reset.",
    ], "Land with bent knees."),
    "standing_low_pulley_deltoid_raise": ([
        "Stand side-on to a low cable holding the handle with the far hand.",
        "Raise your arm out to the side to shoulder height.",
        "Lower slowly. Do all reps, then switch.",
    ], "Slight bend in your elbow."),
    "standing_low_pulley_one_arm_triceps_extension": ([
        "Face away from a low cable holding the handle behind your head in one hand.",
        "Straighten your arm overhead.",
        "Lower slowly. Do all reps, then switch.",
    ], "Keep your elbow pointing up."),
    "standing_military_press": ([
        "Stand holding a barbell at your collarbone.",
        "Press it straight overhead.",
        "Lower it back.",
    ], "Squeeze your glutes so you don't lean back."),
    "standing_olympic_plate_hand_squeeze": ([
        "Hold a weight plate by its rim with your fingers.",
        "Squeeze and hold it at your side.",
        "Hold for the time set. Switch hands.",
    ], "Squeeze hard."),
    "standing_one_arm_cable_curl": ([
        "Stand facing a low cable holding the handle in one hand.",
        "Curl it up.",
        "Lower slowly. Do all reps, then switch.",
    ], "Keep your elbow by your side."),
    "standing_one_arm_dumbbell_curl_over_incline_bench": ([
        "Stand behind an incline bench, one upper arm resting on the top, holding a dumbbell.",
        "Curl it up.",
        "Lower slowly. Do all reps, then switch.",
    ], "Keep your arm on the bench."),
    "standing_one_arm_dumbbell_triceps_extension": ([
        "Stand holding a dumbbell overhead in one hand.",
        "Lower it behind your head.",
        "Straighten your arm. Do all reps, then switch.",
    ], "Keep your elbow pointing up."),
    "standing_overhead_barbell_triceps_extension": ([
        "Stand holding a barbell overhead with a close grip.",
        "Lower it behind your head.",
        "Straighten your arms.",
    ], "Keep your elbows pointing up."),
    "standing_palm_in_one_arm_dumbbell_press": ([
        "Stand holding a dumbbell at your shoulder, palm facing in.",
        "Press it overhead.",
        "Lower it. Do all reps, then switch.",
    ], "Don't lean to the side."),
    "standing_palms_in_dumbbell_press": ([
        "Stand holding two dumbbells at your shoulders, palms facing in.",
        "Press them overhead.",
        "Lower slowly.",
    ], "Don't lean back."),
    "standing_palms_up_barbell_behind_the_back_wrist_curl": ([
        "Stand holding a barbell behind your thighs, palms facing back.",
        "Curl your wrists up.",
        "Lower slowly.",
    ], "Only your wrists move."),
    "standing_rope_crunch": ([
        "Stand facing away from a high cable holding a rope by your head.",
        "Crunch down by curling your chest towards your hips.",
        "Come up slowly.",
    ], "Move from your stomach."),
    "standing_towel_triceps_extension": ([
        "Hold a towel behind your head with one hand while the other hand pulls down on it.",
        "Straighten the top arm against the pull.",
        "Lower and repeat. Switch arms.",
    ], "The bottom hand sets how hard it is."),
    "standing_two_arm_overhead_throw": ([
        "Stand holding a medicine ball overhead.",
        "Throw it forward hard.",
        "Pick it up and repeat.",
    ], "Step into the throw."),
    "star_jump": ([
        "Squat down a little with arms by your sides.",
        "Jump up spreading your arms and legs into a star.",
        "Land softly with feet together.",
    ], "Land with bent knees."),
    "step_up_with_knee_raise": ([
        "Stand facing a box or step.",
        "Step up with one foot and lift the other knee up high.",
        "Step down. Alternate legs.",
    ], "Stand tall at the top."),
    "stiff_leg_barbell_good_morning": ([
        "Rest a barbell on your upper back, legs nearly straight.",
        "Push your hips back and lean forward with a flat back.",
        "Stand back up.",
    ], "Keep your back flat."),
    "stiff_legged_barbell_deadlift": ([
        "Stand holding a barbell at your thighs, knees slightly bent.",
        "Push your hips back and lower the bar down your legs.",
        "Stand back up.",
    ], "Keep your back flat."),
    "stiff_legged_dumbbell_deadlift": ([
        "Stand holding two dumbbells at your thighs, knees slightly bent.",
        "Push your hips back and lower them down your legs.",
        "Stand back up.",
    ], "Keep your back flat."),
    "straight_arm_dumbbell_pullover": ([
        "Lie on a bench holding a dumbbell above your chest with straight arms.",
        "Lower it back over your head.",
        "Pull it back over your chest.",
    ], "Keep your arms almost straight."),
    "straight_arm_pulldown": ([
        "Stand facing a high cable holding a bar with straight arms.",
        "Pull it down to your thighs.",
        "Let it back up slowly.",
    ], "Keep your arms straight."),
    "straight_bar_bench_mid_rows": ([
        "Lie face down on a high bench holding a bar below you.",
        "Row it up to the bench.",
        "Lower slowly.",
    ], "Squeeze your shoulder blades."),
    "straight_raises_on_incline_bench": ([
        "Lie face down on an incline bench holding a light bar with straight arms.",
        "Raise it forward in front of you.",
        "Lower slowly.",
    ], "Light weight."),
    "stride_jump_crossover": ([
        "Stand beside a low box with one foot on top.",
        "Jump across the box, landing with the other foot on top.",
        "Keep going side to side.",
    ], "Stay light on your feet."),
    "sumo_deadlift": ([
        "Stand with feet wide and toes out, the bar over your feet.",
        "Grip the bar inside your knees and bend down with a flat back.",
        "Stand up, then lower it.",
    ], "Push your knees out."),
    "sumo_deadlift_with_bands": ([
        "Set up a sumo deadlift with bands on the bar.",
        "Lift it to standing.",
        "Lower it with control.",
    ], "It gets harder near the top."),
    "sumo_deadlift_with_chains": ([
        "Set up a sumo deadlift with chains on the bar.",
        "Lift it to standing.",
        "Lower it with control.",
    ], "Push your knees out."),
    "supine_chest_throw": ([
        "Lie on your back holding a medicine ball at your chest.",
        "Throw it straight up.",
        "Catch it and repeat.",
    ], "Throw hard."),
    "supine_one_arm_overhead_throw": ([
        "Lie on your back holding a medicine ball overhead in one hand.",
        "Sit up and throw it forward.",
        "Reset. Switch arms.",
    ], "Throw with your stomach and arm together."),
    "supine_two_arm_overhead_throw": ([
        "Lie on your back holding a medicine ball overhead.",
        "Sit up and throw it forward.",
        "Reset and repeat.",
    ], "Throw hard."),
    "suspended_fallout": ([
        "Kneel or stand holding the straps with straight arms.",
        "Lean forward, letting your arms go overhead.",
        "Pull back up.",
    ], "Keep your back flat."),
    "suspended_push_up": ([
        "Hold the straps in a push-up position.",
        "Lower your chest between your hands.",
        "Push back up.",
    ], "Keep the straps steady."),
    "suspended_reverse_crunch": ([
        "Get into a push-up position with your feet in the straps.",
        "Pull your knees towards your chest.",
        "Straighten your legs.",
    ], "Keep your back flat."),
    "suspended_row": ([
        "Hold the straps and lean back with straight arms.",
        "Pull your chest to your hands.",
        "Lower slowly.",
    ], "Keep your body in one line."),
    "suspended_split_squat": ([
        "Stand with your back foot in a strap.",
        "Lower your back knee towards the floor.",
        "Push up. Do all reps, then switch.",
    ], "Keep your front knee over your foot."),
    "svend_press": ([
        "Squeeze two small weight plates together at your chest.",
        "Press them straight out in front of you.",
        "Bring them back.",
    ], "Keep squeezing the plates."),
    "t_bar_row_with_handle": ([
        "Straddle a barbell anchored at one end, with a handle under the plates.",
        "Row it to your chest.",
        "Lower slowly.",
    ], "Keep your back flat."),
    "tate_press": ([
        "Lie on a bench holding two dumbbells above your chest, ends touching.",
        "Bend your elbows out to lower them to your chest.",
        "Straighten your arms.",
    ], "Keep your upper arms still."),
    "thigh_abductor": ([
        "Sit in the machine with the pads on the outside of your knees.",
        "Push your knees apart.",
        "Return slowly.",
    ], "Sit tall."),
    "thigh_adductor": ([
        "Sit in the machine with the pads on the inside of your knees.",
        "Squeeze your knees together.",
        "Return slowly.",
    ], "Sit tall."),
    "tire_flip": ([
        "Squat down and grip the bottom of the tyre.",
        "Drive up and forward to stand it up.",
        "Push it over.",
    ], "Drive with your legs."),
    "trap_bar_deadlift": ([
        "Stand inside the trap bar and grip the handles.",
        "Push the floor away to stand up.",
        "Lower it the same way.",
    ], "Keep your back flat."),
    "tricep_dumbbell_kickback": ([
        "Hinge forward with one hand on a bench, holding a dumbbell, elbow bent at your side.",
        "Straighten your arm back.",
        "Return slowly.",
    ], "Keep your upper arm still."),
    "triceps_overhead_extension_with_rope": ([
        "Face away from a cable holding a rope behind your head.",
        "Straighten your arms forward and up.",
        "Return slowly.",
    ], "Keep your elbows pointing forward."),
    "triceps_pushdown_rope_attachment": ([
        "Stand facing a high cable holding a rope.",
        "Push it down until your arms are straight, spreading the rope.",
        "Let it up slowly.",
    ], "Keep your elbows by your sides."),
    "triceps_pushdown_v_bar_attachment": ([
        "Stand facing a high cable holding a V-bar.",
        "Push it down until your arms are straight.",
        "Let it up slowly.",
    ], "Keep your elbows by your sides."),
    "tuck_crunch": ([
        "Lie on your back with knees bent towards your chest.",
        "Curl your shoulders up towards your knees.",
        "Lower slowly.",
    ], "Small, controlled move."),
    "two_arm_dumbbell_preacher_curl": ([
        "Sit at a preacher bench holding two dumbbells.",
        "Curl them up.",
        "Lower slowly.",
    ], "Keep your arms on the pad."),
    "two_arm_kettlebell_clean": ([
        "Stand over a kettlebell holding it with both hands.",
        "Drive your hips forward and pull it to your chest.",
        "Lower it with control.",
    ], "Power comes from your hips."),
    "two_arm_kettlebell_jerk": ([
        "Hold two kettlebells at your shoulders.",
        "Dip and drive them overhead.",
        "Lower them.",
    ], "Use your legs."),
    "two_arm_kettlebell_military_press": ([
        "Hold two kettlebells at your shoulders.",
        "Press them overhead.",
        "Lower slowly.",
    ], "Don't lean back."),
    "two_arm_kettlebell_row": ([
        "Hinge forward holding two kettlebells.",
        "Row them to your ribs.",
        "Lower slowly.",
    ], "Keep your back flat."),
    "underhand_cable_pulldowns": ([
        "Sit at a pulldown with palms facing you.",
        "Pull the bar to your chest.",
        "Let it up slowly.",
    ], "Pull your elbows down towards your ribs."),
    "upright_barbell_row": ([
        "Stand holding a barbell at your thighs with a close grip.",
        "Pull it up towards your chin.",
        "Lower slowly.",
    ], "Stop at chest height if it pinches."),
    "upright_cable_row": ([
        "Stand facing a low cable holding a bar.",
        "Pull it up towards your chin.",
        "Lower slowly.",
    ], "Elbows lead."),
    "upright_row_with_bands": ([
        "Stand on a band holding the ends.",
        "Pull them up towards your chin.",
        "Lower slowly.",
    ], "Elbows lead."),
    "v_bar_pulldown": ([
        "Sit at a pulldown holding a V-bar.",
        "Pull it to your upper chest.",
        "Let it up slowly.",
    ], "Pull your elbows down towards your ribs."),
    "v_bar_pullup": ([
        "Hang from a V-bar over a pull-up bar.",
        "Pull your chest up to it.",
        "Lower slowly.",
    ], "Keep your shoulders down."),
    "vertical_swing": ([
        "Stand wide holding one dumbbell with both hands between your legs.",
        "Drive your hips forward to swing it up overhead.",
        "Let it swing back down.",
    ], "Power comes from your hips."),
    "weighted_ball_hyperextension": ([
        "Lie face down over a ball or back extension bench, holding a weight at your chest.",
        "Lower your upper body.",
        "Lift back up to straight.",
    ], "Don't arch past straight."),
    "weighted_ball_side_bend": ([
        "Lie sideways over an exercise ball holding a weight at your chest.",
        "Lift your upper body sideways.",
        "Lower. Do all reps, then switch.",
    ], "Move slowly."),
    "weighted_bench_dip": ([
        "Sit on a bench edge with a plate on your lap and hands by your hips, then slide off.",
        "Bend your elbows to lower yourself.",
        "Push back up.",
    ], "Keep your back close to the bench."),
    "weighted_crunches": ([
        "Lie on your back holding a plate on your chest.",
        "Curl your shoulders up.",
        "Lower slowly.",
    ], "Breathe out as you come up."),
    "weighted_jump_squat": ([
        "Hold a light barbell on your back.",
        "Squat a little and jump up.",
        "Land softly and repeat.",
    ], "Use a light weight."),
    "weighted_pull_ups": ([
        "Hang from a bar with extra weight on a belt.",
        "Pull your chin over the bar.",
        "Lower slowly.",
    ], "Keep your shoulders down."),
    "weighted_sissy_squat": ([
        "Stand holding a weight on your chest, holding a support with the other hand.",
        "Lean back and bend your knees forward, rising onto your toes.",
        "Come back up.",
    ], "Go only as low as is comfortable."),
    "weighted_sit_ups_with_bands": ([
        "Lie on your back with a band anchored behind you and a plate on your chest.",
        "Sit all the way up.",
        "Lower slowly.",
    ], "Keep your feet down."),
    "weighted_squat": ([
        "Stand holding a weight plate at your chest.",
        "Squat down.",
        "Stand back up.",
    ], "Keep your chest up."),
    "wide_grip_barbell_bench_press": ([
        "Lie on the bench with your hands wider than usual on the bar, well outside your shoulders.",
        "Lower the bar to your chest.",
        "Press it up.",
    ], "Keep your shoulder blades back."),
    "wide_grip_decline_barbell_bench_press": ([
        "Lie on a decline bench with your hands well outside your shoulders on the bar.",
        "Lower the bar to your lower chest.",
        "Press it up.",
    ], "Use a spotter."),
    "wide_grip_decline_barbell_pullover": ([
        "Lie on a decline bench holding a bar above your chest, hands wider than your shoulders.",
        "Lower it back over your head.",
        "Pull it back over your chest.",
    ], "Light weight."),
    "wide_grip_lat_pulldown": ([
        "Sit at the pulldown machine, thighs under the pads, and hold the bar wider than your shoulders, where it bends.",
        "Pull the bar to your upper chest.",
        "Let it up slowly.",
    ], "Pull your elbows down towards your ribs."),
    "wide_grip_pulldown_behind_the_neck": ([
        "Sit at the pulldown machine, thighs under the pads, and hold the bar wider than your shoulders.",
        "Pull the bar down behind your head.",
        "Let it up slowly.",
    ], "Only if your shoulders allow it."),
    "wide_grip_rear_pull_up": ([
        "Hang from a bar with your hands wider than your shoulders.",
        "Pull up so the bar goes behind your head.",
        "Lower slowly.",
    ], "Only if your shoulders allow it."),
    "wide_grip_standing_barbell_curl": ([
        "Stand holding a barbell, hands wider than your shoulders.",
        "Curl it up.",
        "Lower slowly.",
    ], "Keep your elbows still."),
    "wide_stance_barbell_squat": ([
        "Set a bar on your upper back with feet wide.",
        "Squat down.",
        "Stand back up.",
    ], "Push your knees out."),
    "wide_stance_stiff_legs": ([
        "Stand with feet wide holding a barbell, legs nearly straight.",
        "Push your hips back and lower the bar.",
        "Stand back up.",
    ], "Keep your back flat."),
    "wind_sprints": ([
        "Stand at a start line.",
        "Sprint for the distance set.",
        "Walk back and repeat.",
    ], "Build up speed."),
    "wrist_roller": ([
        "Hold the wrist roller, a short bar with a weight on a cord, out in front of you with straight arms.",
        "Turn the bar forward, one wrist then the other, until the cord is wound up and the weight reaches the bar.",
        "Roll it back down slowly.",
    ], "Keep your arms up."),
    "wrist_rotations_with_straight_bar": ([
        "Hold a light bar in front of you.",
        "Rotate your wrists back and forth.",
        "Keep going.",
    ], "Light weight."),
    "yoke_walk": ([
        "Step under the yoke and stand up with it on your upper back.",
        "Walk forward with short steps.",
        "Keep going for the distance set.",
    ], "Stay tall."),
    "zercher_squats": ([
        "Hold a barbell in the crook of your elbows.",
        "Squat down.",
        "Stand back up.",
    ], "Keep your chest up."),
    "zottman_curl": ([
        "Stand holding two dumbbells, palms forward.",
        "Curl them up, then turn your palms down.",
        "Lower them slowly palms down.",
    ], "Lower slowly."),
    "zottman_preacher_curl": ([
        "Sit at a preacher bench holding a dumbbell, palm up.",
        "Curl it up, then turn your palm down.",
        "Lower it slowly palm down.",
    ], "Keep your arm on the pad."),
}
