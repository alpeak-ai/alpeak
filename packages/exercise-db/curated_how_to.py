"""Hand-written how-tos for the curated exercises (the planner's most common picks).

Three short steps and one key cue each, in plain words (first outside tester,
2026-11-29: "I didn't know how to do half of these"). `IMAGE_FROM` names the
free-exercise-db (public domain) entry whose picture shows the same movement.
"""

from __future__ import annotations

# id -> (steps, cue)
HOW_TO: dict[str, tuple[list[str], str]] = {
    "barbell_back_squat": ([
        "Set the bar on your upper back, hands just outside your shoulders, feet about shoulder width.",
        "Sit down between your heels, knees following your toes, until your thighs are at least level.",
        "Drive through your whole foot to stand back up.",
    ], "Keep your chest up and your back flat the whole way."),
    "goblet_squat": ([
        "Hold one dumbbell or kettlebell upright against your chest, feet a little wider than your hips.",
        "Sit down between your heels, elbows inside your knees, as low as you can with a flat back.",
        "Push through your whole foot to stand tall.",
    ], "Keep the weight close to your chest."),
    "leg_press": ([
        "Sit with your back flat on the pad and your feet hip width in the middle of the platform.",
        "Release the safety and bend your knees towards your chest until your hips start to lift.",
        "Press the platform away without locking your knees.",
    ], "Keep your lower back on the pad."),
    "bulgarian_split_squat": ([
        "Hold a dumbbell in each hand and rest the top of your back foot on a bench behind you.",
        "Lower until your front thigh is about level, front knee over your foot.",
        "Push through the front foot to stand. Do all reps, then switch legs.",
    ], "Most of your weight stays on the front foot."),
    "romanian_deadlift": ([
        "Stand tall holding the weight in front of your thighs, knees slightly bent.",
        "Push your hips back and slide the weight down your legs until you feel a stretch behind your thighs.",
        "Squeeze your glutes to bring your hips forward and stand tall.",
    ], "Keep your back flat; the movement is at the hips, not the knees."),
    "conventional_deadlift": ([
        "Stand with the bar over the middle of your feet, grip it just outside your legs.",
        "Bend your knees until your shins touch the bar, chest up, back flat.",
        "Push the floor away and stand up with the bar close to your legs, then lower it the same way.",
    ], "Keep the bar touching your legs all the way."),
    "hip_thrust": ([
        "Sit with your upper back against a bench and the weight across your hips, feet flat.",
        "Drive through your heels to lift your hips until your body is straight from shoulders to knees.",
        "Squeeze your glutes at the top, then lower with control.",
    ], "Tuck your chin and keep your ribs down at the top."),
    "back_extension": ([
        "Set the pad just below your hips and hook your heels under the foot rest.",
        "Lower your upper body forward with a flat back until you feel a stretch.",
        "Raise yourself until your body is in one straight line.",
    ], "Stop at straight; don't arch back past it."),
    "kettlebell_swing": ([
        "Stand with feet a little wider than your hips, kettlebell on the floor in front of you.",
        "Hike it back between your legs, hips back and back flat.",
        "Snap your hips forward to swing it to chest height, then let it fall back and repeat.",
    ], "The power comes from your hips, not your arms."),
    "barbell_bench_press": ([
        "Lie on the bench with your eyes under the bar, feet flat, hands a little wider than shoulders.",
        "Lower the bar with control to the middle of your chest.",
        "Press it back up until your arms are straight.",
    ], "Keep your shoulder blades squeezed together on the bench."),
    "dumbbell_bench_press": ([
        "Lie on a bench with a dumbbell in each hand at chest level, feet flat on the floor.",
        "Press the dumbbells up until your arms are straight above your chest.",
        "Lower them slowly until your elbows are a little below the bench.",
    ], "Elbows about 45 degrees from your body, not flared out."),
    "push_up": ([
        "Hands on the floor a little wider than your shoulders, body straight from head to heels.",
        "Bend your elbows to lower your chest to just above the floor.",
        "Push back up to straight arms.",
    ], "Keep your hips in line; don't let them sag."),
    "machine_chest_press": ([
        "Set the seat so the handles are at chest height and sit with your back on the pad.",
        "Press the handles forward until your arms are almost straight.",
        "Let them come back slowly until you feel a stretch in your chest.",
    ], "Keep your shoulders down and back against the pad."),
    "cable_fly": ([
        "Set both pulleys at shoulder height, take a handle in each hand and step forward.",
        "With a slight bend in your elbows, bring your hands together in front of your chest.",
        "Open your arms slowly until you feel a stretch, then repeat.",
    ], "Keep the same bend in your elbows the whole time."),
    "overhead_press": ([
        "Stand with the bar on the front of your shoulders, hands just outside shoulder width.",
        "Press the bar straight up, moving your head back a little to let it pass.",
        "Lock your arms out overhead, then lower it to your shoulders.",
    ], "Squeeze your glutes so your lower back doesn't arch."),
    "dumbbell_shoulder_press": ([
        "Sit or stand holding a dumbbell in each hand at shoulder height, palms forward.",
        "Press the dumbbells up until your arms are straight overhead.",
        "Lower them slowly back to shoulder height.",
    ], "Keep your ribs down and your back against the pad if seated."),
    "lateral_raise": ([
        "Stand holding a light dumbbell in each hand at your sides.",
        "With a slight bend in your elbows, raise your arms out to the side up to shoulder height.",
        "Lower them slowly.",
    ], "Lead with your elbows and keep your shoulders away from your ears."),
    "barbell_row": ([
        "Hold the bar with hands just outside your knees, hinge forward until your chest is over the bar.",
        "Pull the bar to your lower ribs, squeezing your shoulder blades together.",
        "Lower it with control until your arms are straight.",
    ], "Keep your back flat and still; only your arms move."),
    "seated_cable_row": ([
        "Sit with your feet on the plate, knees slightly bent, and hold the handle with straight arms.",
        "Pull the handle to your belly, squeezing your shoulder blades together.",
        "Let your arms straighten slowly.",
    ], "Sit tall; don't rock back to pull."),
    "chest_supported_db_row": ([
        "Lie face down on an incline bench with a dumbbell in each hand hanging down.",
        "Pull the dumbbells up towards your hips, elbows close to your body.",
        "Lower them slowly to straight arms.",
    ], "Keep your chest on the pad the whole time."),
    "seated_machine_row": ([
        "Set the seat so the handles are at chest height and rest your chest on the pad.",
        "Pull the handles towards you, squeezing your shoulder blades together.",
        "Let your arms straighten slowly.",
    ], "Keep your chest on the pad; don't lean back."),
    "inverted_row": ([
        "Lie under a bar set about waist height and grip it a little wider than shoulders.",
        "With your body straight and heels on the floor, pull your chest up to the bar.",
        "Lower yourself slowly to straight arms.",
    ], "Easier: bend your knees. Harder: walk your feet further forward."),
    "pull_up": ([
        "Hang from the bar with your hands a little wider than your shoulders.",
        "Pull yourself up until your chin is over the bar.",
        "Lower yourself slowly to straight arms.",
    ], "Start each rep by pulling your shoulders down, away from your ears."),
    "lat_pulldown": ([
        "Sit with your thighs under the pad and grip the bar a little wider than your shoulders.",
        "Pull the bar down to your upper chest, leaning back slightly.",
        "Let it rise slowly until your arms are straight.",
    ], "Think of pulling your elbows down to your sides."),
    "walking_lunge": ([
        "Stand tall, holding dumbbells at your sides if you use them.",
        "Take a long step forward and lower your back knee towards the floor.",
        "Push through your front foot and step straight into the next lunge with the other leg.",
    ], "Keep your front knee over your foot."),
    "reverse_lunge": ([
        "Stand tall with your feet hip width.",
        "Step one foot back and lower your back knee towards the floor.",
        "Push through your front foot to return to standing. Alternate legs.",
    ], "Keep your chest up and most of your weight on the front foot."),
    "step_up": ([
        "Stand facing a box or bench, holding a dumbbell in each hand.",
        "Put one whole foot on it and push through that foot to stand up on top.",
        "Step down with control. Do all reps, then switch legs.",
    ], "Push with the top leg; don't spring off the bottom one."),
    "farmers_carry": ([
        "Pick up a heavy weight in each hand and stand tall.",
        "Walk with short, steady steps for the time or distance set.",
        "Put the weights down with a flat back.",
    ], "Shoulders back and down; don't let the weights pull you sideways."),
    "plank": ([
        "Rest on your forearms and toes, elbows under your shoulders.",
        "Make one straight line from your head to your heels.",
        "Hold, breathing steadily.",
    ], "Squeeze your glutes and don't let your hips sag."),
    "hanging_leg_raise": ([
        "Hang from a bar with straight arms.",
        "Raise your legs in front of you until your thighs are at least level.",
        "Lower them slowly without swinging.",
    ], "Easier: bend your knees."),
    "cable_crunch": ([
        "Kneel facing a high pulley, holding the rope beside your head.",
        "Curl your chest down towards your knees, rounding your back.",
        "Uncurl slowly back to upright.",
    ], "Keep your hips still; the bend is in your spine."),
    "pallof_press": ([
        "Stand side-on to a cable or band at chest height, holding the handle at your chest.",
        "Press it straight out in front of you and hold for a moment.",
        "Bring it back to your chest. Do all reps, then face the other way.",
    ], "Don't let the cable twist you; stay square."),
    "dumbbell_curl": ([
        "Stand holding a dumbbell in each hand, palms facing forward.",
        "Curl the weights up towards your shoulders, elbows by your sides.",
        "Lower them slowly to straight arms.",
    ], "Don't swing; keep your elbows still."),
    "triceps_pushdown": ([
        "Stand facing a high pulley and hold the bar or rope with your elbows at your sides.",
        "Push down until your arms are straight.",
        "Let your hands come back up to chest height slowly.",
    ], "Only your forearms move; keep your elbows pinned."),
    "face_pull": ([
        "Set a rope at face height and hold an end in each hand, palms facing in.",
        "Pull the rope towards your face, hands moving apart beside your ears.",
        "Let your arms straighten slowly.",
    ], "Finish with your elbows high and shoulder blades squeezed."),
    "standing_calf_raise": ([
        "Stand on the edge of a step or the machine with your heels hanging off.",
        "Rise up onto your toes as high as you can.",
        "Lower your heels slowly below the step.",
    ], "Pause at the top and at the bottom of each rep."),
    "russian_twist": ([
        "Sit with your knees bent and lean back a little, feet on the floor or just off it.",
        "Turn your chest and hands to one side.",
        "Turn to the other side. That's two reps.",
    ], "Keep your back long; turn from your ribs, not just your arms."),
    "dead_bug": ([
        "Lie on your back, arms up, knees bent over your hips.",
        "Slowly straighten one leg and reach the opposite arm overhead.",
        "Bring them back and switch sides.",
    ], "Keep your lower back pressed into the floor."),
    "reverse_crunch": ([
        "Lie on your back with your knees bent and feet off the floor.",
        "Curl your hips off the floor, bringing your knees towards your chest.",
        "Lower your hips slowly.",
    ], "Move slowly; don't use momentum."),
    "mountain_climbers": ([
        "Start in a push-up position, hands under your shoulders.",
        "Drive one knee towards your chest.",
        "Switch legs quickly, like running in place.",
    ], "Keep your hips low and level."),
    "flutter_kicks": ([
        "Lie on your back, legs straight, hands under your hips.",
        "Lift your feet a little off the floor.",
        "Kick your legs up and down in small, quick movements.",
    ], "Keep your lower back on the floor."),
    "lying_leg_raise": ([
        "Lie on your back with your legs straight and hands by your sides.",
        "Raise your legs until they point at the ceiling.",
        "Lower them slowly, stopping just above the floor.",
    ], "Easier: bend your knees. Keep your lower back down."),
    "side_plank": ([
        "Lie on your side, elbow under your shoulder, legs straight.",
        "Lift your hips so your body is one straight line.",
        "Hold, then switch sides.",
    ], "Easier: bend your knees and rest on them."),
    "hollow_body_hold": ([
        "Lie on your back, arms overhead and legs straight.",
        "Press your lower back down and lift your shoulders and legs off the floor.",
        "Hold, breathing steadily.",
    ], "Easier: bend your knees or bring your arms to your sides."),
    "bicycle_crunch": ([
        "Lie on your back, hands lightly behind your head, knees lifted.",
        "Bring one elbow towards the opposite knee as the other leg straightens.",
        "Switch sides in a pedalling motion.",
    ], "Turn from your ribs; don't pull on your neck."),
    "v_up": ([
        "Lie on your back, arms overhead and legs straight.",
        "Lift your arms and legs at the same time to reach for your toes.",
        "Lower back down slowly.",
    ], "Easier: bend your knees as you come up."),
    # free-exercise-db entries that come without steps.
    "iron_cross": ([
        "Stand holding a light dumbbell in each hand at your sides.",
        "Raise your arms out to the sides and to the front, to shoulder height, in one smooth arc.",
        "Lower them slowly to your sides.",
    ], "Use light weights and keep a slight bend in your elbows."),
    "one_arm_kettlebell_swings": ([
        "Stand with feet a little wider than your hips, one kettlebell in one hand.",
        "Hike it back between your legs, hips back and back flat.",
        "Snap your hips forward to swing it to chest height. Do all reps, then switch hands.",
    ], "The power comes from your hips, not your arm."),
    "push_press": ([
        "Stand with the bar on the front of your shoulders, hands just outside shoulder width.",
        "Dip a few centimetres by bending your knees, then drive up hard through your legs.",
        "Use that drive to press the bar overhead, then lower it to your shoulders.",
    ], "Dip straight down; keep your chest up."),
    "side_bridge": ([
        "Lie on your side, elbow under your shoulder, legs straight.",
        "Lift your hips so your body is one straight line.",
        "Hold, then switch sides.",
    ], "Easier: bend your knees and rest on them."),
    "side_jackknife": ([
        "Lie on your side with your legs straight and your top hand behind your head.",
        "Lift your legs and bring your top elbow towards your hip at the same time.",
        "Lower slowly. Do all reps, then switch sides.",
    ], "Move slowly and squeeze at the top."),
}

# Curated id -> free-exercise-db id whose picture shows the same movement.
IMAGE_FROM: dict[str, str] = {
    "barbell_back_squat": "Barbell_Full_Squat",
    "goblet_squat": "Goblet_Squat",
    "leg_press": "Leg_Press",
    "bulgarian_split_squat": "Split_Squat_with_Dumbbells",
    "romanian_deadlift": "Romanian_Deadlift",
    "conventional_deadlift": "Barbell_Deadlift",
    "hip_thrust": "Barbell_Hip_Thrust",
    "back_extension": "Hyperextensions_Back_Extensions",
    "kettlebell_swing": "One-Arm_Kettlebell_Swings",
    "barbell_bench_press": "Barbell_Bench_Press_-_Medium_Grip",
    "dumbbell_bench_press": "Dumbbell_Bench_Press",
    "push_up": "Pushups",
    "machine_chest_press": "Machine_Bench_Press",
    "cable_fly": "Cable_Crossover",
    "overhead_press": "Standing_Military_Press",
    "dumbbell_shoulder_press": "Dumbbell_Shoulder_Press",
    "lateral_raise": "Side_Lateral_Raise",
    "barbell_row": "Bent_Over_Barbell_Row",
    "seated_cable_row": "Seated_Cable_Rows",
    "chest_supported_db_row": "Dumbbell_Incline_Row",
    "seated_machine_row": "Seated_Cable_Rows",
    "inverted_row": "Inverted_Row",
    "pull_up": "Pullups",
    "lat_pulldown": "Wide-Grip_Lat_Pulldown",
    "walking_lunge": "Bodyweight_Walking_Lunge",
    "reverse_lunge": "Dumbbell_Rear_Lunge",
    "step_up": "Dumbbell_Step_Ups",
    "farmers_carry": "Farmers_Walk",
    "plank": "Plank",
    "hanging_leg_raise": "Hanging_Leg_Raise",
    "cable_crunch": "Cable_Crunch",
    "pallof_press": "Pallof_Press",
    "dumbbell_curl": "Dumbbell_Bicep_Curl",
    "triceps_pushdown": "Triceps_Pushdown",
    "face_pull": "Face_Pull",
    "standing_calf_raise": "Standing_Calf_Raises",
    "russian_twist": "Russian_Twist",
    "dead_bug": "Dead_Bug",
    "reverse_crunch": "Reverse_Crunch",
    "mountain_climbers": "Mountain_Climbers",
    "flutter_kicks": "Flutter_Kicks",
    "lying_leg_raise": "Flat_Bench_Lying_Leg_Raise",
    "side_plank": "Side_Bridge",
    "bicycle_crunch": "Air_Bike",
    "bodyweight_good_morning": "Good_Morning",
}
