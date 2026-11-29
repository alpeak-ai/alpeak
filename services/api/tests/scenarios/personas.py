"""Athlete personas: who they are, what they told the coach, and how they actually trained.

Each persona is a realistic athlete the product must get right. `intake` is what they
*declared* in onboarding (DESIGN.md §7: goal, experience, frequency, equipment, injuries);
`history` is the Garmin record the coach can *infer* from (§5). Expectations about what the
coach should conclude live next to the journeys in `test_*.py`, keyed by persona name.

Adding a persona: describe it here, add it to `PERSONAS`, then add its expectations to the
journey tables. Keep loads, frequencies and recovery numbers plausible — these are the
athletes the coach is for, not edge-case fuzz.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.models import SINGLE_USER_ID, CoachNote, UserModel
from app.models.body import ActivityLevel, LifeStage
from app.models.user import ExperienceLevel

from .history import History, Lift, Phase

FULL_GYM = ["barbell", "dumbbell", "machine", "cable", "body only"]


@dataclass(frozen=True)
class Persona:
    name: str
    story: str = field(repr=False)
    intake: UserModel = field(repr=False)
    history: History = field(repr=False)


# --------------------------------------------------------------------- workouts
SQUAT = Lift("Barbell Back Squat", sets=5, reps=5, start_kg=100.0, weekly_gain_kg=0.5)
BENCH = Lift("Barbell Bench Press", sets=5, reps=5, start_kg=75.0, weekly_gain_kg=0.3)
DEADLIFT = Lift("Barbell Deadlift", sets=3, reps=5, start_kg=130.0, weekly_gain_kg=0.6)
ROW = Lift("Barbell Bent Over Row", sets=4, reps=8, start_kg=60.0, weekly_gain_kg=0.25)
OHP = Lift("Overhead Press", sets=4, reps=6, start_kg=45.0, weekly_gain_kg=0.15)
PULLUP = Lift("Pull Up", sets=4, reps=8, start_kg=None)

STEADY_A = (SQUAT, BENCH, ROW)
STEADY_B = (DEADLIFT, OHP, PULLUP)

#: 40 weeks of Mon/Wed/Fri barbell training with linear progress: squat 100 → 120 kg 5×5.
STEADY_INTERMEDIATE = Persona(
    name="steady_intermediate",
    story=(
        "Trains Mon/Wed/Fri after work for 9+ months, A/B barbell full body, ~55 min, "
        "steady linear progress, good recovery. The 'happy path' athlete."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["get stronger"],
        experience_level=ExperienceLevel.intermediate,
        days_per_week=3,
        session_minutes=60,
        equipment=FULL_GYM,
        constraints_asked=True,
    ),
    history=History(
        phases=(Phase(weeks=40, weekdays=(0, 2, 4), workouts=(STEADY_A, STEADY_B)),),
        seed=11,
    ),
)

#: 24 good weeks at 4×/week, then 16 weeks with no strength training at all.
RETURNING_AFTER_LAYOFF = Persona(
    name="returning_after_layoff",
    story=(
        "Was training 4×/week, then a new job stopped everything for ~4 months. Comes back "
        "today and still thinks of themselves as intermediate. Needs a conservative ramp."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["build muscle"],
        experience_level=ExperienceLevel.intermediate,
        days_per_week=3,
        session_minutes=60,
        equipment=FULL_GYM,
        constraints_asked=True,
    ),
    history=History(
        phases=(
            Phase(weeks=24, weekdays=(0, 1, 3, 4), workouts=(STEADY_A, STEADY_B)),
            Phase(weeks=16, hrv_ms=50.0, resting_hr=58, sleep_hours=6.8),
        ),
        seed=23,
    ),
)

GOBLET = Lift("Dumbbell Goblet Squat", sets=3, reps=12, start_kg=12.0, weekly_gain_kg=0.5)
DB_BENCH = Lift("Dumbbell Bench Press", sets=3, reps=10, start_kg=10.0, weekly_gain_kg=0.25)
DB_ROW = Lift("Dumbbell Row", sets=3, reps=10, start_kg=12.0, weekly_gain_kg=0.25)
PUSHUP = Lift("Push Up", sets=3, reps=12, start_kg=None)

#: 10 weeks of home training, Tue/Sat, dumbbells + bodyweight only, ~40 min.
HOME_DUMBBELL_BEGINNER = Persona(
    name="home_dumbbell_beginner",
    story=(
        "Started lifting at home 10 weeks ago with a pair of adjustable dumbbells. Trains "
        "Tuesday and Saturday for ~40 min. Has no barbell, no machines."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["general fitness"],
        experience_level=ExperienceLevel.beginner,
        days_per_week=2,
        session_minutes=40,
        equipment=["dumbbell", "body only"],
        constraints_asked=True,
    ),
    history=History(
        phases=(
            Phase(
                weeks=10, weekdays=(1, 5), workouts=((GOBLET, DB_BENCH, DB_ROW, PUSHUP),),
                session_minutes=40, hour=9,
            ),
        ),
        seed=5,
    ),
)

#: The steady lifter's history, but they declared a knee injury in onboarding.
KNEE_INJURY = Persona(
    name="knee_injury",
    story=(
        "Same solid barbell history as the steady intermediate, but tweaked a knee last "
        "month and told the coach. The plan must keep load off the knee."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["get stronger"],
        experience_level=ExperienceLevel.intermediate,
        days_per_week=3,
        session_minutes=60,
        equipment=FULL_GYM,
        injuries=["knee"],
        constraints_asked=True,
    ),
    history=STEADY_INTERMEDIATE.history,
)

#: 14 good weeks, then 4 weeks of overreaching: HRV down about a third, resting HR up, short
#: sleep, RPE creeping toward 10 on the same loads. The HRV slide is steep enough that the
#: 7-day vs 28-day reading is below -1 SD whatever weekday the suite runs on (at -2.5/week it
#: read -0.88 on Thursdays, which failed the recovery scenario one day a week).
OVERREACHING = Persona(
    name="overreaching",
    story=(
        "Ramped volume for a meet while sleeping badly. Last 4 weeks: HRV sliding, resting "
        "HR up, every set feels like RPE 9.5+. The coach should notice and ease off."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["get stronger"],
        experience_level=ExperienceLevel.intermediate,
        days_per_week=4,
        session_minutes=75,
        equipment=FULL_GYM,
        constraints_asked=True,
    ),
    history=History(
        phases=(
            Phase(weeks=14, weekdays=(0, 1, 3, 4), workouts=(STEADY_A, STEADY_B)),
            Phase(
                weeks=4, weekdays=(0, 1, 3, 4, 5),
                workouts=(
                    tuple(
                        Lift(lf.name, lf.sets + 1, lf.reps, lf.top_load(14), rpe=9.0,
                             rpe_weekly_drift=0.3)
                        for lf in STEADY_A
                    ),
                    tuple(
                        Lift(lf.name, lf.sets + 1, lf.reps, lf.top_load(14), rpe=9.0,
                             rpe_weekly_drift=0.3)
                        for lf in STEADY_B
                    ),
                ),
                session_minutes=80, hrv_ms=50.0, hrv_weekly_change=-4.0,
                resting_hr=55, rhr_weekly_change=1.5, sleep_hours=6.0,
            ),
        ),
        seed=31,
    ),
)

#: Production shape (2026-11-24 sync bug): a real Garmin history where nothing carries
#: per-set data (strength sessions recorded without logging sets on the watch).
WATCH_NO_SETS = Persona(
    name="watch_no_sets",
    story=(
        "Wears the watch to the gym twice a week but never logs sets on it. "
        "Garmin knows *when* they trained, not what they lifted. The profile build must "
        "still complete cleanly: unknown lift numbers are absent, never null."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["get stronger"],
        experience_level=ExperienceLevel.intermediate,
        days_per_week=3,
        session_minutes=60,
        equipment=FULL_GYM,
        constraints_asked=True,
    ),
    history=History(
        phases=(
            Phase(weeks=12, weekdays=(0, 3), workouts=(STEADY_A, STEADY_B), record_sets=False),
        ),
        seed=41,
    ),
)

LAT_RAISE = Lift("Cable Seated Lateral Raise", sets=3, reps=12, start_kg=7.5, weekly_gain_kg=0.1)
PULLDOWN = Lift("Lat Pulldown", sets=3, reps=10, start_kg=50.0, weekly_gain_kg=0.3)
REVERSE_LUNGE = Lift("Reverse Lunge", sets=3, reps=10, start_kg=12.0, weekly_gain_kg=0.2)
CABLE_ROW = Lift("Seated Cable Row", sets=3, reps=10, start_kg=45.0, weekly_gain_kg=0.3)
DB_PRESS = Lift("Dumbbell Shoulder Press", sets=3, reps=10, start_kg=14.0, weekly_gain_kg=0.2)

#: A tester's shape (2026-11-25 screenshot): Tue/Thu/Sat in a commercial gym, dumbbells,
#: cables and machines, plenty of upper body and lunges, but no squat and no hinge.
UPPER_BODY_GYM_GOER = Persona(
    name="upper_body_gym_goer",
    story=(
        "Goes to the gym Tuesday, Thursday and Saturday for ~50 min. Upper-body heavy "
        "dumbbell, cable and machine work plus reverse lunges; never squats or deadlifts. "
        "Never told the coach how many days or which days they train."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["get stronger"],
        experience_level=ExperienceLevel.intermediate,
        session_minutes=50,
        equipment=FULL_GYM,
        constraints_asked=True,
    ),
    history=History(
        phases=(
            Phase(
                weeks=14, weekdays=(1, 3, 5),
                workouts=((DB_BENCH, PULLDOWN, LAT_RAISE), (REVERSE_LUNGE, CABLE_ROW, DB_PRESS)),
                session_minutes=50, hour=12,
            ),
        ),
        seed=41,
    ),
)

LEG_PRESS = Lift("Leg Press", sets=3, reps=12, start_kg=80.0, weekly_gain_kg=1.0)
MACHINE_CHEST = Lift("Machine Chest Press", sets=3, reps=12, start_kg=30.0, weekly_gain_kg=0.5)

#: A tester's 2026-11-27 report: a fat-loss goal got a plan sold as "ideal for growth and
#: strength". Two months of patchy machine and dumbbell circuits, Mon/Wed/Fri, 45 min.
FAT_LOSS_BEGINNER = Persona(
    name="fat_loss_beginner",
    story=(
        "Joined a gym two months ago to lose fat. Does a machine and dumbbell circuit "
        "Monday, Wednesday and Friday for ~45 min, and misses about one session in four. "
        "Wants the weight to come off without losing muscle; not chasing big lifts."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["lose fat"],
        experience_level=ExperienceLevel.beginner,
        days_per_week=3,
        session_minutes=45,
        equipment=FULL_GYM,
        constraints_asked=True,
    ),
    history=History(
        phases=(
            Phase(
                weeks=8, weekdays=(0, 2, 4),
                workouts=((LEG_PRESS, MACHINE_CHEST, PULLDOWN), (GOBLET, DB_ROW, DB_PRESS)),
                session_minutes=45, attendance=0.75, hour=7,
            ),
        ),
        seed=53,
    ),
)


# ------------------------------------------- capability spread (workouts fit me)
#: No history anywhere: what most people who download the app look like. Everything the
#: planner knows is the onboarding answers, so every level it uses is a guess.
NO_DATA = History(phases=(), seed=61)

#: A tester's 2026-11-27 report: a brand-new account with a fat-loss goal got "Push-Up 3 × 10–15"
#: as the first exercise of the first workout. Many people starting out can't do that.
NEW_TO_TRAINING_FAT_LOSS = Persona(
    name="new_to_training_fat_loss",
    story=(
        "Just joined a gym to lose weight. Has never followed a training plan, has no "
        "watch, and couldn't say how many push-ups they can do (probably a few on their "
        "knees). Three evenings a week, 45 min."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["lose fat"],
        experience_level=ExperienceLevel.beginner,
        days_per_week=3,
        session_minutes=45,
        equipment=FULL_GYM,
        constraints_asked=True,
    ),
    history=NO_DATA,
)

#: Home, no equipment at all: a floor, a wall, a chair.
HOME_NO_KIT = Persona(
    name="home_no_kit",
    story=(
        "Wants to get fitter at home in the living room. Owns no equipment: no bar, no "
        "bands, no ball, no sled. Never trained before. Three mornings a week, 30 min."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["general fitness"],
        experience_level=ExperienceLevel.beginner,
        days_per_week=3,
        session_minutes=30,
        equipment=["body only"],
        constraints_asked=True,
    ),
    history=NO_DATA,
)

#: Home with bands and a pair of light dumbbells, no bench; a knee that hurts when running.
#: Invented, shaped on the first outside tester's setup (2026-11-29): their plan asked for a
#: bench they don't have and dropped every leg exercise for a knee that only hurts on runs.
HOME_LIGHT_KIT = Persona(
    name="home_light_kit",
    story=(
        "Trained at home from an app's programs before. Wants to lose about 4 kg. Has "
        "resistance bands and two 3 kg dumbbells, no bench. Walks to work. Two 30-minute "
        "workouts a week, Monday and Thursday. The knee hurts a little when running."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["fat_loss"],
        experience_level=ExperienceLevel.returning,
        days_per_week=2,
        session_minutes=30,
        equipment=["bands", "body only", "dumbbell"],
        injuries=["knee"],
        activity_level=ActivityLevel.light,
        constraints_asked=True,
    ),
    history=NO_DATA,
)

#: Trains from a wheelchair, at home with bands and dumbbells. Invented, shaped on the
#: first outside tester's setup (2026-11-29): they said they train seated and the plan
#: still had standing and floor exercises.
TRAINS_SEATED = Persona(
    name="trains_seated",
    story=(
        "Uses a wheelchair and trains seated at home with resistance bands and a set of "
        "dumbbells. Wants to feel healthier and stronger. Three 45-minute workouts a week."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["health"],
        experience_level=ExperienceLevel.beginner,
        days_per_week=3,
        session_minutes=45,
        equipment=["bands", "body only", "dumbbell"],
        activity_level=ActivityLevel.inactive,
        constraints_asked=True,
        coach_notes=[CoachNote(kind="condition", text="Trains seated")],
    ),
    history=NO_DATA,
)

#: 64, starting out at a gym with dumbbells and machines.
OLDER_BEGINNER = Persona(
    name="older_beginner",
    story=(
        "64, recently retired, the doctor said to do some strength work. Never lifted. "
        "Dumbbells and machines at the community gym, twice a week, 45 min."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["general fitness"],
        experience_level=ExperienceLevel.beginner,
        days_per_week=2,
        session_minutes=45,
        equipment=["dumbbell", "machine", "body only"],
        age_band="60_69",
        constraints_asked=True,
    ),
    history=NO_DATA,
)

#: Many years of training, but a new phone and no watch: nothing to measure from.
MANY_YEARS_NO_DATA = Persona(
    name="many_years_no_data",
    story=(
        "Has trained for over ten years: strict pull-ups, dips and heavy barbell work are "
        "routine. New to the app with no watch and no logs to import. Four days a week, "
        "60 min, wants muscle."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["build muscle"],
        experience_level=ExperienceLevel.advanced,
        days_per_week=4,
        session_minutes=60,
        equipment=FULL_GYM,
        constraints_asked=True,
    ),
    history=NO_DATA,
)

#: The same novice, but wanting muscle: the twin MANY_YEARS_NO_DATA is compared against.
NEW_TO_TRAINING_MUSCLE = Persona(
    name="new_to_training_muscle",
    story="Never trained. Wants to build some muscle. Four days a week, 60 min, full gym.",
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["build muscle"],
        experience_level=ExperienceLevel.beginner,
        days_per_week=4,
        session_minutes=60,
        equipment=FULL_GYM,
        constraints_asked=True,
    ),
    history=NO_DATA,
)

HEAVY_SQUAT = Lift("Barbell Back Squat", sets=4, reps=5, start_kg=135.0, weekly_gain_kg=0.2)
HEAVY_BENCH = Lift("Barbell Bench Press", sets=4, reps=5, start_kg=100.0, weekly_gain_kg=0.1)
HEAVY_DEADLIFT = Lift("Barbell Deadlift", sets=3, reps=5, start_kg=175.0, weekly_gain_kg=0.2)
STRICT_PULLUP = Lift("Pull Up", sets=4, reps=12, start_kg=None)

#: A year on the watch of heavy, steady barbell work, yet they tapped "A few years",
#: the top answer onboarding offers. The record says more than the word.
SEASONED_LIFTER = Persona(
    name="seasoned_lifter",
    story=(
        "Has lifted seriously for eight years: squat ~140 kg × 5, deadlift ~180 kg × 5, "
        "12 strict pull-ups. The last year of it is on Garmin. Tapped \"A few years\" in "
        "onboarding because there was nothing higher."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["build muscle"],
        experience_level=ExperienceLevel.intermediate,
        days_per_week=4,
        session_minutes=60,
        equipment=FULL_GYM,
        constraints_asked=True,
    ),
    history=History(
        phases=(
            Phase(
                weeks=52, weekdays=(0, 1, 3, 4),
                workouts=((HEAVY_SQUAT, HEAVY_BENCH, STRICT_PULLUP),
                          (HEAVY_DEADLIFT, OHP, ROW)),
                session_minutes=60, attendance=0.9,
            ),
        ),
        seed=67,
    ),
)

# ------------------------------------------- beyond lifting (coached for who I am)
#: A tester's 2026-11-28 ask: the coach should fit people who don't look like lifters. Each of
#: these four says the same few words a real person would, and the plan should differ in
#: kind of exercise, dose and how much moving-about it asks for, not just in reps.

#: A new mum, four months after the birth, cleared at her check-up, at home.
NEW_MUM = Persona(
    name="new_mum",
    story=(
        "Had her first baby four months ago and was cleared to exercise at her postnatal "
        "check. Was active before the pregnancy but never followed a plan. At home with a "
        "pair of light dumbbells, naps permitting: three times a week, 30 min."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["get back in shape after having a baby"],
        experience_level=ExperienceLevel.beginner,
        days_per_week=3,
        session_minutes=30,
        equipment=["dumbbell", "body only"],
        age_band="30_44",
        sex="female",
        activity_level=ActivityLevel.light,
        life_stage=LifeStage.after_birth,
        constraints_asked=True,
    ),
    history=NO_DATA,
)

#: Starting from a high body weight and very low fitness.
HIGH_BODYWEIGHT_START = Persona(
    name="high_bodyweight_start",
    story=(
        "135 kg, gets out of breath on stairs, has never exercised regularly. The doctor "
        "said to start moving. A local gym with machines and dumbbells, three times a "
        "week, 30 min."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["lose weight, I'm 135 kg and very unfit"],
        experience_level=ExperienceLevel.beginner,
        days_per_week=3,
        session_minutes=30,
        equipment=["machine", "dumbbell", "body only"],
        age_band="45_59",
        activity_level=ActivityLevel.inactive,
        height_cm=172,
        body_mass_kg=135,
        constraints_asked=True,
    ),
    history=NO_DATA,
)

#: 72, at home with no kit, wants to stay independent.
INDEPENDENT_SENIOR = Persona(
    name="independent_senior",
    story=(
        "72, lives alone and wants to keep doing everything without help: stairs, "
        "shopping bags, getting up from the floor. Worried about falling. At home with a "
        "sturdy chair and a wall, twice a week, 30 min."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["stay strong and independent, keep my balance"],
        experience_level=ExperienceLevel.beginner,
        days_per_week=2,
        session_minutes=30,
        equipment=["body only"],
        age=72,
        constraints_asked=True,
    ),
    history=NO_DATA,
)

#: The contrast: a few years of training, 5 kg to lose before a wedding.
WEDDING_CUT = Persona(
    name="wedding_cut",
    story=(
        "Has trained in a gym for a few years and wants to lose about 5 kg for their "
        "wedding in three months. Full gym, four times a week, 45 min."
    ),
    intake=UserModel(
        user_id=SINGLE_USER_ID,
        goals=["lose 5 kg for my wedding"],
        experience_level=ExperienceLevel.intermediate,
        days_per_week=4,
        session_minutes=45,
        equipment=FULL_GYM,
        constraints_asked=True,
    ),
    history=NO_DATA,
)


PERSONAS: dict[str, Persona] = {
    p.name: p
    for p in (
        STEADY_INTERMEDIATE,
        RETURNING_AFTER_LAYOFF,
        HOME_DUMBBELL_BEGINNER,
        KNEE_INJURY,
        OVERREACHING,
        WATCH_NO_SETS,
        UPPER_BODY_GYM_GOER,
        FAT_LOSS_BEGINNER,
        NEW_TO_TRAINING_FAT_LOSS,
        HOME_NO_KIT,
        HOME_LIGHT_KIT,
        TRAINS_SEATED,
        OLDER_BEGINNER,
        MANY_YEARS_NO_DATA,
        NEW_TO_TRAINING_MUSCLE,
        SEASONED_LIFTER,
        NEW_MUM,
        HIGH_BODYWEIGHT_START,
        INDEPENDENT_SENIOR,
        WEDDING_CUT,
    )
}

#: Personas with nothing to sync: journeys about what the profile learns from history skip
#: them (there is nothing to learn).
NO_HISTORY: frozenset[str] = frozenset(n for n, p in PERSONAS.items() if not p.history.phases)
