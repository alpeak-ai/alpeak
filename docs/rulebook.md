# Rule book v1.6.0

Generated from `services/api/app/rulebook/` by `uv run python -m app.rulebook.docs`; edit the JSON, not this page. DESIGN.md §10 explains the model.

105 rules, 30 mechanism claims, 30 sources. Basis: **evidence** (meta-analyses, systematic or narrative reviews, position stands, guidelines), **consensus** (expert Delphi), **convention** (coaching practice, no study behind it), **preference** (the athlete's call), **safety** (validator invariants in code, locked). **reference** rules are seeded for the coach and later work; the planner doesn't read them yet.

## Goal

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `goal.bands.v1` | **Your goal sets the shape of the plan.** strength …; conditioning …; fat_loss …; after_birth …; health …; order …; fallback hypertrophy. The goal kinds (app/models/goal.py GoalKind) are read in `order`, first match wins: a return after birth, then everyday strength and independence ("stay strong and independent" is not a heavy-strength goal), then strength, fat loss and fitness; anything else is muscle. fat_loss, health and after_birth are focuses inside the conditioning band: same dose and rests, but the coach explains the plan in the athlete's terms, never as built for growth or maximal strength. | convention | Heavy loads for maximal strength (moderate); Rep ranges and loads for muscle growth (moderate) |
| `goal.fat_loss_outside.v1` | **Losing fat: what happens outside the workouts does most of the work.** start_minutes …; default_start_minutes 100; goal_minutes 150 (range 150-200); goal_minutes_high 200 (range 150-300); check_in_after_week 2. EASO 2021: exercise training on its own brings on average no more than 2-3 kg of weight loss; 150-200 min a week of at least moderate aerobic exercise helps weight and fat loss, and resistance training limits the muscle lost (obesity_exercise_training, aerobic_weekly_minutes). So a fat-loss plan says so once, in plain words, when it is built (the plan-ready message and its Why?), sets a weekly walking target from how much the athlete moves now (convention: inactive people start lower and build up, as the WHO advises starting small), and asks how it's going after week check_in_after_week (check_ins 'moving'). The coach gives one small step at a time, never calorie targets or a diet; eating that feels out of control goes to a doctor or dietitian. | evidence | Exercise when starting from a high body weight (moderate); How much moving a week (moderate) |

## Dose

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `dose.strength.compound.v1` | **Sets and reps for strength, big lifts.** rep_low 4 (range 3-6); rep_high 6 (range 5-8); rir 2 (range 1-3); sets 3 (range 2-5). Ranges, not exact numbers: inside the range the planner picks what fits the athlete. | evidence | Heavy loads for maximal strength (moderate); How close to failure for strength (low) |
| `dose.strength.isolation.v1` | **Sets and reps for strength, smaller exercises.** rep_low 8 (range 6-15); rep_high 12 (range 8-20); rir 2 (range 1-3); sets 3 (range 2-4). Ranges, not exact numbers: inside the range the planner picks what fits the athlete. | evidence | Rep ranges and loads for muscle growth (moderate) |
| `dose.hypertrophy.compound.v1` | **Sets and reps for muscle, big lifts.** rep_low 6 (range 5-15); rep_high 12 (range 8-30); rir 1 (range 0-3); sets 3 (range 2-5). Ranges, not exact numbers: inside the range the planner picks what fits the athlete. | evidence | Rep ranges and loads for muscle growth (moderate); How close to failure for muscle growth (moderate) |
| `dose.hypertrophy.isolation.v1` | **Sets and reps for muscle, smaller exercises.** rep_low 10 (range 8-20); rep_high 15 (range 10-30); rir 1 (range 0-3); sets 3 (range 2-5). Ranges, not exact numbers: inside the range the planner picks what fits the athlete. | evidence | Rep ranges and loads for muscle growth (moderate); How close to failure for muscle growth (moderate) |
| `dose.conditioning.compound.v1` | **Sets and reps for fitness, big lifts.** rep_low 10 (range 8-15); rep_high 15 (range 12-20); rir 2 (range 1-3); sets 3 (range 2-4). Ranges, not exact numbers: inside the range the planner picks what fits the athlete. | evidence | Rep ranges and loads for muscle growth (moderate); Minimum strength training for health (moderate) |
| `dose.conditioning.isolation.v1` | **Sets and reps for fitness, smaller exercises.** rep_low 12 (range 10-20); rep_high 20 (range 15-30); rir 1 (range 0-3); sets 3 (range 2-4). Ranges, not exact numbers: inside the range the planner picks what fits the athlete. | evidence | Rep ranges and loads for muscle growth (moderate); Rest for muscular endurance work (low) |
| `dose.hold.v1` | **Core holds are timed.** work_seconds 40 | convention | — |
| `dose.bodyweight.v1` | **Bodyweight exercises: more reps, then a harder version.** — | convention | — |
| `dose.guessed_level.v1` | **A rep target you can reach while we learn your level.** rep_low 5 (range 3-8); rep_high 10 (range 8-12). Coaching practice, not a study: a target someone can't reach on the first set teaches them the plan isn't for them. Applies until a logged set or the athlete's own word sets the level. | convention | — |

## Effort

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `effort.rir.v1` | **Effort: reps left in the tank.** — | evidence | Reps in reserve (RIR) and RPE (low) |
| `effort.beginner_start.v1` | **New to training: easier first weeks.** extra_rir 1 (range 0-2); easy_weeks 2 (range 1-3). Coaching practice, not a study: new lifters misjudge how close they are to failure, and form comes first. | convention | — |

## Volume

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `volume.strength.main_lift.v1` | **Extra sets on your main lift.** main_sets 4 (range 3-5) | evidence | Weekly sets for strength (moderate) |
| `volume.weekly_floor.v1` | **Enough weekly sets for each muscle.** min_sets_per_muscle 6 (range 4-10). An advisory, not a hard limit: the coach is told, nothing is blocked. | evidence | Weekly sets for muscle growth (low) |
| `volume.lighter_day.v1` | **A lighter workout on the day you're tired.** sets_minus 1; min_sets 2. A weekday the athlete reports low energy keeps the same exercises with one set fewer (never below two), every week of the block. | preference | — |

## Frequency

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `frequency.default_days.v1` | **How many days a week, if you haven't said.** days 3 (range 2-4); min_days 1; max_days 6 | evidence | Minimum strength training for health (moderate); Training frequency for muscle growth (moderate) |
| `frequency.athlete.v1` | **The days a week you asked for.** —. At equal weekly volume frequency matters little, so the athlete's schedule wins. | preference | Training frequency for strength (moderate) |

## Split

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `split.full_body.v1` | **Whole-body workouts up to 3 days a week.** max_days 3 | evidence | Split vs full-body routines (moderate); Training frequency for muscle growth (moderate) |
| `split.upper_lower.v1` | **Upper-body and lower-body days from 4 days a week.** from_days 4 | evidence | Split vs full-body routines (moderate); Recovery between sessions for the same muscle (low) |

## Schedule

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `schedule.spread.v1` | **Workouts spread across the week.** 1 …; 2 …; 3 …; 4 …; 5 …; 6 … | evidence | Recovery between sessions for the same muscle (low) |
| `schedule.start_this_week.v1` | **Start this week, on your days.** —. Starting now, on a day the athlete chose, beats waiting for a Monday; the short week sits outside the block's week-to-week progression. | preference | — |
| `schedule.athlete_days.v1` | **Your training days.** —. Used unless the days break a recovery rule (full body on back-to-back days); then the default spread. | preference | — |

## Planned events

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `events.spacing.v1` | **Space lifting and sport that work the same muscles.** min_hours 48; intensity_weight …. The same 48 h same-muscle rule the validator enforces between sessions, applied to a planned sport. How much a sport loads a muscle (the intensity weights) is coaching convention. | evidence | Recovery between sessions for the same muscle (low) |
| `events.option_score.v1` | **The best ways to fit your week around an event.** weights …; eased_factor 0.5; max_options 3. Score = 100 x share of the week's sets kept, minus 3 per set for the event's muscles within 48 h (weighted by intensity), 5 per lifting session on a hard event's day, 3 per session moved, 1 per day it moves and 1 per eased lift. Eased lifts (one set fewer, one more rep in reserve) count half. | convention | — |
| `events.recurring.v1` | **Your week built around a weekly sport.** —. Weekdays are chosen to keep the sport's muscles 48 h from lifting for them, staying as close as possible to the athlete's own training days. | preference | — |
| `events.unavailable.v1` | **No workout on days you can't train.** — | preference | — |

## Exercise selection and order

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `selection.pattern_order.v1` | **Exercise order in each workout.** full …; upper …; lower …. Multi-joint patterns before single-joint ones; full-body days rotate the order so each pattern leads some day. | convention | Exercise order (moderate) |
| `selection.main_lift_first.v1` | **Your main lift comes first.** — | evidence | Exercise order (moderate) |
| `selection.lower_main_every_full_day.v1` | **Legs in every whole-body workout.** odd_day …; even_day …; position 1. The rotating pattern order alone left the third of three full-body days with no squat or hinge. The first workable pattern of the day's list is placed second (after the day's lead), so a short session keeps it. | convention | Training frequency for muscle growth (moderate); Exercise order (moderate) |
| `selection.undertrained_lead.v1` | **What you've trained least comes first.** — | evidence | Exercise order (moderate); Weekly sets for muscle growth (low) |
| `selection.preferred_lift.v1` | **Lifts you already do come first.** — | preference | — |
| `selection.preferred_equipment.v1` | **Your preferred equipment first.** — | preference | — |
| `selection.staples_first.v1` | **Proven lifts before new ones.** rank …; default_rank 2 | convention | — |
| `selection.capability.v1` | **Exercises at your level.** —. Capability ladders (DESIGN.md §5): within the current rung is fine, one rung up only as the block's stretch. | convention | — |
| `selection.stretch.v1` | **One harder exercise to aim for each plan.** budget … | convention | — |
| `selection.never.v1` | **Never anything you ruled out.** — | preference | — |
| `selection.dislikes.v1` | **Exercises you dislike stay out.** — | preference | — |
| `selection.injury.v1` | **Nothing that loads an injury.** — | safety | — |
| `selection.equipment.v1` | **Only the equipment you have.** — | preference | — |
| `selection.beginner_basics.v1` | **New to training: the basics, nothing advanced.** —. Coaching practice, not a study: landing, fast lifts and intermediate-level movements need a base of strength and technique first. Exercises the athlete already does stay; the athlete or the coach can still add others by name, and the block's one stretch may be a step harder. | convention | — |
| `selection.easy_to_pair.v1` | **Losing fat: exercises that are quick to set up and pair well.** goals …; later …; picks …. Coaching practice: in paired sets the athlete moves between two exercises every round, so dumbbells, machines, cables, kettlebells and bodyweight come before barbell lifts that need a rack or a loaded bar (the superset review behind time.paired_sets.v1 advises against pairing heavy free-weight lifts). The picks are the plain, beginner-level staples for each movement that set up in seconds; outside them, other non-barbell lifts come first. Only for people new to lifting, coming back, or whose experience isn't known: an experienced lifter on a cut keeps the barbell lifts that hold their strength, and a barbell squat or hinge leading the day is done on its own rather than paired. Barbell lifts also still come when nothing else fits, when the athlete prefers a barbell, or when they already do the lift. | convention | — |
| `selection.simple_versions_first.v1` | **New to lifting: the dumbbell or machine version of each main lift first.** beginner_entry …; ready_sessions 6 (range 4-12). Coaching practice, not a study: a goblet squat, a dumbbell Romanian deadlift and a dumbbell or machine press teach the movement with less to set up and less skill than the barbell lifts, which matters when nobody is there to coach the technique. Applies with no logged sets and no word on the athlete's level, when they said they are new to lifting (onboarding asks). After ready_sessions workouts on that version in the last 12 weeks, the family counts as ready, so the next plan's one stretch can be the barbell version (selection.stretch.v1). Someone who already lifts with a barbell, or says so, starts there. | convention | — |
| `selection.start_below_entry.v1` | **New to training and starting low: the easiest version of each exercise, with full reps.** rungs_below 1 (range 0-2). Applies to beginners who are 60 or over, back after having a baby, starting from a high body weight or mostly sitting day to day, until a logged set or their own word sets the level. The step down keeps the dose's reps (10-15 at an easy effort) instead of the guessed-level 5-10 (dose.guessed_level.v1): the NSCA statement starts older beginners at 10-15 reps at low loads, as summarised by Kravitz (UNM). | convention | — |
| `selection.priority_lift.v1` | **The lift that matters most to you leads its day.** —. An athlete's stated priority lift gets the first slot of the day it is trained, where effort and technique are best. | preference | — |
| `selection.focus_area.v1` | **What you asked to work on, every workout.** —. A focus area the athlete named (posture, mobility, core, balance) gets one exercise at the end of each workout. | preference | — |

## New exercises

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `novelty.budget.v1` | **New exercises come in with a new plan, a few at a time.** budget …; stale_blocks …. Coaching practice. Reviews on exercise variation are not checked into the rule book yet; the evidence engine (roadmap PR 10) may back or move this. | convention | — |
| `novelty.continuity.v1` | **Last plan's lifts stay.** —. Coaching practice. Reviews on exercise variation are not checked into the rule book yet; the evidence engine (roadmap PR 10) may back or move this. | convention | — |
| `novelty.stalled.v1` | **A stuck lift gets a variation.** exposures 3 (range 2-6). Coaching practice. Reviews on exercise variation are not checked into the rule book yet; the evidence engine (roadmap PR 10) may back or move this. | convention | — |
| `novelty.stale.v1` | **Smaller exercises change after a few plans.** — | preference | — |
| `novelty.new.v1` | **Say when an exercise is new to you.** — | convention | — |
| `novelty.veto.v1` | **A new exercise you turned down isn't offered again.** dislike_after 3 | preference | — |

## Session time

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `time.exercise_count.v1` | **How many exercises fit your workout length.** default 5; medium_minutes 45; medium 7; long_minutes 60; long 8; min 3; fill …. An upright count the session is then trimmed to fit (time.session_window.v1); a day with fewer patterns than the count fills with accessories on muscles it hasn't trained. Was 6 at 60 and 7 at 75 minutes until 2026-11-27: a 60-minute window got 35-41 minutes of training. | convention | — |
| `time.session_window.v1` | **Workouts fit the time you have.** —. Main lifts come first, so the tail goes first when time is short. | preference | Training frequency for strength (moderate) |
| `time.superset_accessories.v1` | **The last two exercises are done back to back.** trailing 2 | evidence | Time-efficient training and supersets (low) |
| `time.paired_sets.v1` | **Losing fat on limited time: every exercise paired with one for another body part.** goals …. Pairs a legs exercise with an upper-body one (or core), so one muscle group rests while the other works; the main lift still comes first, on its own when it is a barbell squat or hinge. For fat loss, the lifting keeps muscle while the weight comes off, and the time it saves goes to the cardio at the end. The review behind it advises against pairing heavy free-weight lifts, so a fat-loss plan picks exercises that are quick to set up (selection.easy_to_pair.v1). Other goals pair only the last two exercises (time.superset_accessories.v1). | evidence | Time-efficient training and supersets (low); Exercise when starting from a high body weight (moderate) |

## Rest

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `rest.strength.v1` | **Rest between sets, strength goal.** heavy 180 (range 120-240); compound 150 (range 90-210); isolation 90 (range 30-150); core 60 (range 30-120) | evidence | Rest between sets for strength (moderate) |
| `rest.hypertrophy.v1` | **Rest between sets, muscle goal.** heavy 150 (range 90-210); compound 120 (range 60-180); isolation 75 (range 30-135); core 60 (range 30-120) | evidence | Rest between sets for muscle growth (low); Rest between sets for strength (moderate) |
| `rest.conditioning.v1` | **Rest between sets, fitness goal.** heavy 120 (range 60-180); compound 90 (range 30-150); isolation 60 (range 30-120); core 45 (range 30-105) | evidence | Rest for muscular endurance work (low); Rest between sets for muscle growth (low) |
| `rest.lift_class.v1` | **Which sets get the longest rest.** heavy_max_reps 5. Main lift, heavy barbell squat or hinge, or 5 reps or fewer: heavy. | convention | — |
| `rest.easy_sets.v1` | **Easier sets rest a little less.** rir_at_least 3; minus_seconds 15 | convention | — |
| `rest.superset_round.v1` | **Rest after each round.** strength 120; hypertrophy 90; conditioning 60 | evidence | Time-efficient training and supersets (low) |
| `rest.transition.v1` | **Rest between exercises.** floor 90; cap 180. The longer of the two exercises' rests, floored for setup, capped so sessions don't drag. | convention | — |
| `rest.stated.v1` | **A rest your coach set stays.** — | preference | — |

## Progression

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `progression.first_log_rung.v1` | **Your first logged sets set the right version of the exercise.** easy_rpe 7. Coaching practice: missing the bottom of the range means the rung is too hard; clearing the top with plenty left means it's too easy. One workout is enough to move a guess. | convention | — |
| `progression.double.v1` | **More reps first, then more weight.** load_step_pct … | evidence | Progressive overload and double progression (moderate) |
| `progression.medium_loop.v1` | **Changes wait for two workouts of evidence.** min_sessions 2; max_sets_change 1; min_sets 2 | convention | — |

## Block

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `block.length.v1` | **How long a plan lasts.** weeks 4 (range 4-8). The first plan, or nothing yet to go on: 4 weeks with the last one lighter, the short end of the every-4-to-8-weeks lighter week coaches use. How often a lighter week is needed depends on how the athlete responds, so later plans adjust (block.length.response.v1). | consensus | Deloads (low) |
| `block.length.response.v1` | **Plan length follows how your last plan went.** step_weeks 1; min_weeks 4 (range 4-8); max_weeks 6 (range 4-8); min_adherence 0.75. Went well = at least min_adherence of the planned workouts done and no forecast lift below its band: one week longer, up to max_weeks (coaches stay cautious, so 6 of the 4-8 range). Lifts below their band, or feeling worn out, bring it back to min_weeks. Otherwise the same length as last time. | consensus | Deloads (low) |
| `block.length.event.v1` | **A plan that ends on your big day.** min_weeks 3; max_weeks 8 (range 4-8); rest_days_before 1 (range 0-6). Something the athlete wants to be at their best for (a race, a competition, a test) min_weeks to max_weeks after the plan starts: the plan ends the week of it, that week is lighter, and there is no workout on the day or the rest_days_before before it. | consensus | Tapering before an event (low); Deloads (low) |
| `block.length.asked.v1` | **The plan length you asked for.** min_weeks 2; max_weeks 16 | preference | — |
| `block.length.ramp.v1` | **A ramp-up week on top after a break.** extra_weeks 1. The ramp-up week (ramp.return.v1) is added to the plan rather than taking the place of a normal training week. | evidence | Returning after a break from training (low) |

## What you told the coach

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `feedback.too_hard.v1` | **Easier after a plan that felt too hard.** sets_minus 1; min_sets 2. From the athlete's answer at the end of the last plan (or after its first week): weekly sets drop by one per exercise, never under min_sets; the lighter week stays as built. | preference | — |
| `feedback.too_easy.v1` | **Harder after a plan that felt too easy.** rir_minus 1; min_rir 1; sets_plus 1; max_sets 5. One rep fewer left in the tank where there are 2 or more (never under min_rir), else one more set on the first exercise of each workout (up to max_sets). | preference | — |
| `feedback.variety.v1` | **New exercises, or the same ones, as you asked.** more high; fewer low. Sets the novelty budget for this plan only (novelty.*): high when they asked for new exercises or didn't enjoy the plan, low when they asked to keep the same ones. | preference | — |
| `feedback.shorter.v1` | **Shorter workouts after ones that took too long.** minutes_minus 10 (range 5-20); min_minutes 20. The athlete's workout length goes down by minutes_minus (from what they set, or what the last plan's workouts took), and stays as their setting. | preference | — |

## Deload

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `deload.last_week.v1` | **The last week of a plan is lighter.** min_block_weeks 4; sets_minus 1; min_sets 2 | consensus | Deloads (low) |

## Ramp after a break

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `ramp.return.v1` | **Ease back in after a break.** main_sets_minus 1; extra_rir 1; min_sets 2 | evidence | Returning after a break from training (low) |
| `ramp.detraining.v1` | **When a break is long enough to ease back in.** days_off 14 | evidence | Returning after a break from training (low) |

## Age

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `age.older_adults.v1` | **From 60: a gentler start and balance work.** from_age 60; extra_rir 1 (range 0-2); easy_weeks 2 (range 1-3); balance_min_days 3 | evidence | Strength training for older adults (moderate) |
| `age.midlife.v1` | **From 45: a slightly gentler first week.** from_age 45; extra_rir 1 (range 0-1); easy_weeks 1 (range 1-2). Coaching practice, not a study: an easier first week costs little at any age. | convention | — |

## Sex

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `sex.same_program.v1` | **Same exercises and principles for everyone.** —. No claim in this rule book backs a sex-specific program, so the planner uses none. Sex is kept for the profile and for future evidence-backed rules only. | convention | — |

## Starting load

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `load.e1rm_start.v1` | **Starting weight from your own sets.** round_kg 2.5. Every source (your history, the usual weight x reps you gave, your last logged sets) becomes one estimated best single (mean of Epley and Brzycki for logged sets); the starting weight is Epley's estimate inverted at the bottom of the rep range plus the reps in reserve, in 2.5 kg steps. A weight you gave wins over older history; sets you log after it win over it. | convention | — |

## Moving more

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `cardio.weekly_minutes.v1` | **Moving more: easy cardio in every workout, about 150 minutes a week in all.** weekly_minutes 150 (range 150-300); finisher_minutes 10 (range 5-20); short_finisher_minutes 5 (range 3-10); short_below_minutes 45; full_finisher_goals …; goals …; picks …. WHO 2020: 150-300 min a week of moderate activity for adults, after birth too; EASO 2021: 150-200 min for weight and fat loss. Most of it is walking outside the workouts; the in-workout minutes are a start, kept short in a short session so the strength work still fits. Except for fat loss (full_finisher_goals): moving more counts most for that goal, and its paired sets (time.paired_sets.v1) free the minutes, so the finisher keeps its full length in a short workout. Low-impact machines come first (bike, elliptical) for every body; at home, a brisk walk or marching on the spot. Goals that are only muscle or strength get none added (the athlete can still ask). | evidence | How much moving a week (moderate) |

## Forecasts

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `forecast.lifts.v1` | **Where your key lifts are heading this plan.** max_lifts 5 (range 3-5); max_reps 12. Main lifts first (the first exercise of a session), then other loaded compounds, by how often the block trains them. Lifts with no logged weight, timed work and bodyweight sets get no forecast. | convention | — |
| `forecast.rate.v1` | **How fast your lifts go up each week.** history_weeks 52; min_points 4; full_weight_points 12; max_pct 2.0 (range 1-3); prior_pct …. A straight line through the weekly best e1RM over the last year. Your own rate takes full weight from 12 weekly points; fewer points blend it with the prior by training age. A falling line counts as holding (0 %): a plan aims to at least keep what you have. Prior rates are coaching rules of thumb (beginners gain fastest), not a study figure. | convention | — |
| `forecast.adjust.v1` | **Adjusted for how often you train and how much.** default_adherence 0.85; adherence_floor 0.5; volume_weight 0.25 (range 0-0.5); volume_min 0.85; volume_max 1.15. The rate scales with the share of planned sessions you usually do, and by a quarter of the block's change in weekly sets for the lift's pattern (capped at ±15 %). Deload weeks hold. | convention | — |
| `forecast.band.v1` | **The likely range.** min_half_width_pct 2.5 (range 1.5-5); prior_widen 1.5; stale_days 28; stale_widen 1.5; widen_per_week 0.1; round_kg …; break_loss_pct_per_week 1.0; break_loss_max_pct 15. Half-width = the scatter of your weekly bests around the trend line, at least 2.5 %; ×1.5 on a prior rate or when the last log is over 4 weeks old; +10 % per week ahead. After a break of over 4 weeks the baseline drops 1 % per week off beyond the first two (at most 15 %): strength falls during a break, more the longer it lasts; the exact figure is a rule of thumb. | convention | Returning after a break from training (low) |
| `forecast.check.v1` | **Expected against what you lifted.** ahead_sessions 2; below_weeks 2 (range 2-3); missed_share 0.25; short_sleep_hours 6.5; sleep_drop_hours 0.5; hrv_drop_sd 1.0; off_plan_minutes 90. Ahead: above the band in the latest week with logs, acted on once 2 sessions beat it (one good day never moves the plan). Below: under it 2 weeks running, then look for a visible cause first (missed sessions, short or worse sleep, HRV down, sport outside the plan loading the same muscles) and name it before easing. | convention | — |

## Edits

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `change.coach.v1` | **A change you asked for.** —. Edits the athlete asks for win over the plan's defaults, inside the safety limits. | preference | — |

## Safety (locked)

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `safety.volume_ceiling.v1` | **Not too many weekly sets for each muscle.** max_sets_per_muscle 22. The studies don't establish an upper limit; this ceiling is a conservative guard. | safety | Weekly sets for muscle growth (low) |
| `safety.sets_per_exercise.v1` | **Not too many sets of one exercise.** max_sets 10 | safety | — |
| `safety.weekly_increase.v1` | **Training goes up gradually week to week.** max_increase 4 | safety | — |
| `safety.same_muscle_recovery.v1` | **No same muscle two days in a row.** min_hours 48 | safety | Recovery between sessions for the same muscle (low) |
| `safety.rest_bounds.v1` | **Rests stay sensible.** min_seconds 30; max_seconds 300; min_timed_seconds 10 | safety | — |
| `safety.pain.v1` | **Working around pain and injuries.** —. Pain screening, protected regions and swaps are code, outside the rule book's reach. | safety | — |

## Reference

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `concurrent.endurance.v1` | **Endurance training alongside lifting.** — | evidence · reference | Combining running or cardio with lifting (moderate) |

| `maintenance.busy_weeks.v1` | **Keeping your strength in a busy stretch.** sessions_per_week 1; sets_per_exercise 1 | evidence · reference | Keeping strength in a busy stretch (moderate) |

## Who the plan is for

| Rule | What it does | Basis | Evidence |
|---|---|---|---|
| `population.after_birth.v1` | **Back after having a baby: a gentle start, core and pelvic floor work, no jumping.** easy_weeks 2 (range 1-4); extra_rir 1 (range 0-2). A gradual return after an uncomplicated birth (ACOG 804). The pelvic floor finisher is a low-risk gentle start: offered to everyone after birth it did not clearly prevent leaking (Woodley 2020), so it never replaces a pelvic health physio. Pregnancy itself is not coached (red_flags). | consensus | Returning to exercise after having a baby (low) |
| `population.high_body_weight.v1` | **Starting from a high body weight: no jumping, nothing that lifts your whole body.** from_bmi 35 (range 30-40); from_kg_without_height 120; whole_body_families …; whole_body_ids …; impact_words …. The evidence (EASO 2021) asks for resistance training at moderate-to-high intensity and a prescription fitted to each person's body size; which moves count as lifting the whole body is coaching practice. A level the athlete shows or tells ("I can do 5 pull-ups") still wins. | convention | Exercise when starting from a high body weight (moderate) |
| `population.trains_seated.v1` | **Training seated: every exercise done from a chair, seated cardio.** cardio_picks …. Which exercises can be done from a chair or wheelchair is coaching practice (the catalog's `seated` tag). Lower-body work is left out: it can't be planned safely seated without knowing more, and the athlete can tell the coach what they can do. | convention | — |
| `population.older_adults.v1` | **Training at 60 and over.** — | evidence · reference | Strength training for older adults (moderate) |

| `recovery.protein.v1` | **Daily protein for lifting.** g_per_kg … | evidence · reference | Protein intake for muscle growth (moderate) |
| `recovery.sleep.v1` | **Sleep.** — | consensus · reference | Sleep and recovery (low) |
| `recovery.hrv_trend.v1` | **Read your heart-rate variability as a trend.** — | evidence · reference | Reading heart rate variability (HRV) (low) |

## Claims

| Claim | Statement | Level, certainty | Sources |
|---|---|---|---|
| `volume_hypertrophy_dose_response` | Across studies, each extra weekly set per muscle was linked to about 0.4% more muscle growth (a linear average). Around 10+ sets a week tended to beat fewer than 5 (about 10% vs 5%), but this trend was not significant. Fewer than 5 sets still build muscle, though less; at least about 4 sets a week is advised. | meta-analysis, low | schoenfeld2017_volume, iversen2021_time |
| `volume_strength_modest` | More weekly sets add a little strength (10+ beats fewer than 5 by a small margin), and a single set 2-3 times a week already raises 1RM in trained men. | meta-analysis, moderate | ralston2017_volume_strength, androulakis2020_min_dose |
| `load_hypertrophy_flat` | In 6-14 week trials of mostly young, untrained or recreationally trained adults, sets taken to volitional failure grew similar muscle with heavy (8RM or fewer), moderate (9-15RM) and light (over 15RM) loads. Differences were small and nonsignificant, though moderate loads ranked best. Heavy loads gave larger strength gains. Evidence is mostly low quality. | meta-analysis, moderate | lopez2021_load, iversen2021_time |
| `load_strength_heavy` | In short programs (about 6-12 weeks) in healthy, mostly young, untrained or recreationally trained adults, heavy loads (about 8RM or heavier) give larger 1RM strength gains than light loads (over 15RM). The edge over moderate loads (9-15RM) is small and not statistically clear. | meta-analysis, moderate | lopez2021_load, acsm2009_progression |
| `proximity_hypertrophy` | Growth improves as sets end closer to failure, but going all the way to failure adds at most a trivial amount. | meta-analysis, moderate | robinson2024_rir, refalo2023_failure, grgic2022_failure |
| `proximity_strength_flat` | In young adults, strength gains were similar whether sets stopped a few reps short of failure or went to failure, especially when training volume was matched. The studies compared failure with non-failure, often 1-3 reps short, so how many reps short is enough is not established. | meta-analysis, low | robinson2024_rir, grgic2022_failure |
| `rir_scale_practical` | Rating effort as reps in reserve can let load follow the lifter's day, though this is argued rather than tested. In squat data, experienced lifters rated it more accurately than novices. Novices should track it as an extra measure until their accuracy is checked. | narrative-review, low | helms2016_rir |
| `frequency_hypertrophy_twice` | Training each muscle at least twice a week grows more than once a week at the same weekly volume. | meta-analysis, moderate | schoenfeld2016_frequency |
| `frequency_strength_volume` | Strength rises with training frequency, but at equal weekly volume frequency stops mattering: spread volume where it fits the week. | meta-analysis, moderate | grgic2018_frequency, iversen2021_time |
| `split_equivalent` | When weekly volume is equal, split and full-body routines showed no significant difference in strength or muscle growth in healthy adults. The confidence intervals are wide and the muscle data are thin, so small differences can't be ruled out. Choosing by preference or schedule is reasonable. | meta-analysis, moderate | ramoscampo2024_split |
| `recovery_48h_same_muscle` | ACSM's 2011 position stand recommends resistance exercise for each major muscle group on 2-3 days a week in apparently healthy adults. The retrieved text does not show a specific 48 h gap between sessions. ACSM 2009 gives whole-program (not per-muscle) frequencies: 2-3 days novice, 3-4 intermediate, 4-5 advanced. | position-stand, low | garber2011_acsm, acsm2009_progression |
| `health_minimum_twice_weekly` | Adults aged 18-64 should do muscle-strengthening for all major muscle groups on at least 2 days a week (ACSM: 2-3 days). Older adults (65+) should add multicomponent activity with balance and strength on 3 or more days. No added benefit at higher volumes has been shown. | guideline, moderate | who2020_guidelines, garber2011_acsm |
| `order_first_gains_most` | Lifts done first in a session gain the most strength (multi-joint lifts first favours them); muscle growth is similar whatever the order. | meta-analysis, moderate | nunes2021_order, acsm2009_progression |
| `rest_strength_longer` | Heavy core lifts get at least 2-3 minutes between sets; 1-2 minutes is enough for assistance work. | position-stand, moderate | acsm2009_progression |
| `rest_hypertrophy_over_60s` | Resting longer than 60 s between sets may give a small or negligible growth benefit, mainly in the thigh, and little or none for the arm or whole body. The evidence is highly uncertain, and it is unclear whether resting beyond 90 s adds anything. No flat response past 90 s is shown. | meta-analysis, low | singer2024_rest |
| `time_efficient_supersets` | Pairing exercises for different muscles in supersets cuts session time by about half. Acute studies found volume was not reduced, and one small 8-week trial in trained men found similar strength gains. The review advises against supersets for heavy free-weight compounds on safety grounds, not outcome data. Evidence is thin. | narrative-review, low | iversen2021_time |
| `progression_double` | Progress by adding load (about 2-10%) once the lifter beats the target reps by 1-2 on two sessions in a row. | position-stand, moderate | acsm2009_progression |
| `deload_reduces_volume` | A deload is a short period of reduced training stress meant to shed physical and mental fatigue, usually by cutting sets or reps, sometimes days, intensity or exercise choice. Coaches commonly use about 7 days (one session to 2 weeks), planned every 4-8 weeks as a precaution or taken earlier when the athlete feels worn out. How often one is needed depends partly on how the athlete responds to training, and coaches are more cautious with athletes than with themselves. Expert consensus only; no effect sizes. | consensus, low | bell2023_deload |
| `taper_before_event` | Before a competition, strength athletes usually taper for about a week (studies used 7-28 days; up to about 2 weeks looked best): weekly sets cut by roughly 30-50% while weights stay heavy, with the last training session a few days (4 ± 2) before. Up to a week without training keeps strength; more than 2 weeks off starts to lose it. Evidence comes from small studies and coach consensus. | systematic-review, low | travis2020_taper, bell2023_deload |
| `detraining_strength_loss` | Stopping resistance training lowers strength, including submaximal strength (SMD -0.62, 95% CI -0.80 to -0.45). The loss differs by training status, age and break length. It is larger in inactive people than in recreational athletes, and apparently larger over 65. Whether the first week back is easier is not shown. | meta-analysis, low | bosquet2013_cessation |
| `maintenance_minimal_dose` | In a busy stretch, one session a week with one hard set per exercise keeps strength and size for months, as long as the load stays heavy. | narrative-review, moderate | spiering2021_maintenance |
| `concurrent_compatible` | Adding endurance training to lifting does not cost muscle growth or maximal strength on average. Explosive strength is blunted a little, more when both are done in the same session. Whether running interferes more than cycling is unclear: the older meta-analysis says yes, the newer one found no difference. | meta-analysis, moderate | schumann2022_concurrent, wilson2012_concurrent |
| `older_adults_progressive` | Older adults (65+) should do varied multicomponent activity that emphasises balance and strength training at moderate or greater intensity on 3 or more days a week, adjusting effort to their fitness level. Resistance training is a powerful way to counter age-related loss of muscle mass, strength and function. | position-stand, moderate | fragala2019_older, who2020_guidelines |
| `protein_plateau` | Gains from lifting level off above about 1.6 g of protein per kg per day; up to about 2.2 g/kg covers almost everyone. | meta-analysis, moderate | morton2018_protein |
| `sleep_individual` | Expert consensus says a one-size-fits-all 7-9 hours is unlikely to be ideal for athletes. Sleep need should be individualised to the athlete's perceived needs, with habitual sleep protected and ongoing risks avoided. Long-term sleep improvement seems to help performance; direct evidence that it aids recovery is limited. | consensus, low | walsh2021_sleep |
| `hrv_averaged` | Read HRV as an average over repeated measures, tracked over time against the athlete's own baseline, rather than from one day's value. In elite endurance athletes the evidence is mixed, and practical monitoring methods are not yet established. | narrative-review, low | plews2013_hrv |
| `rest_endurance_short` | For muscular endurance, one narrative review recommends sets of 12 or more reps with rests under 2 minutes, taken close to failure (RIR 0-1), as most of an endurance session. This is expert guidance, not a measured effect, and it was not tested against longer rests. | narrative-review, low | helms2016_rir |
| `after_birth_gradual_return` | After an uncomplicated birth, exercise is safe and worth doing: build up gradually towards about 150 minutes of moderate activity a week. Pelvic floor exercises can start soon after birth; they rarely cause harm, but offered to everyone after birth they did not clearly prevent leaking, so they are a gentle start rather than a cure. Pain, heaviness or leaking is a reason to stop and see a doctor or pelvic health physio. | guideline, low | acog2020_804, woodley2020_pfmt, who2020_guidelines |
| `obesity_exercise_training` | For adults with obesity, about 150-200 minutes a week of at least moderate aerobic exercise helps weight and fat loss, and resistance training at moderate-to-high intensity limits the muscle lost while losing weight. Exercise training on its own brings on average no more than 2-3 kg of weight loss. The prescription should fit the person's capacity and body size. | consensus, moderate | oppert2021_easo |
| `aerobic_weekly_minutes` | Adults should get 150-300 minutes a week of moderate activity (or 75-150 of vigorous), plus muscle-strengthening work on 2 or more days. For weight and fat loss, about 150-200 minutes a week of at least moderate aerobic exercise is advised. After an uncomplicated birth, build back up to about 150 minutes a week gradually. | guideline, moderate | who2020_guidelines, oppert2021_easo, acog2020_804 |

## Sources

Each source was opened on the date shown; *read* says how much of it.

- **`schoenfeld2017_volume`** Schoenfeld BJ, Ogborn D, Krieger JW (2017). [Dose-response relationship between weekly resistance training volume and increases in muscle mass: a systematic review and meta-analysis](https://doi.org/10.1080/02640414.2016.1210197). *J Sports Sci 35(11):1073-1082*. meta-analysis; 15 studies, mostly untrained adults (loads >=65% 1RM, >=6 weeks). Finding: Each extra weekly set added about 0.37% growth; 10+ sets a week trended above fewer than 5 (9.8% vs 5.4%, P=0.074), a trend that weakened when one study was removed. *Read: full_text, 2026-11-26. published online 19 Jul 2016, print 2017; full text read from an author-hosted PDF copy.*
- **`schoenfeld2016_frequency`** Schoenfeld BJ, Ogborn D, Krieger JW (2016). [Effects of resistance training frequency on measures of muscle hypertrophy: a systematic review and meta-analysis](https://doi.org/10.1007/s40279-016-0543-8). *Sports Med 46(11):1689-1697*. meta-analysis; adults without chronic disease or injury (10 studies, volume-equated). Finding: Training a muscle twice a week grew more than once a week (ES 0.49 vs 0.30); whether three times beats twice is open. *Read: abstract, 2026-11-26.*
- **`grgic2018_frequency`** Grgic J, Schoenfeld BJ, Davies TB, et al. (2018). [Effect of resistance training frequency on gains in muscular strength: a systematic review and meta-analysis](https://doi.org/10.1007/s40279-018-0872-x). *Sports Med 48(5):1207-1220*. meta-analysis; 22 studies, mostly untrained participants. Finding: Strength gains rose with sessions per week (ES 0.74 at 1/week to 1.08 at 4+), but not once weekly volume was equated. *Read: abstract, 2026-11-26.*
- **`ralston2017_volume_strength`** Ralston GW, Kilgore L, Wyatt FB, Baker JS (2017). [The effect of weekly set volume on strength gain: a meta-analysis](https://doi.org/10.1007/s40279-017-0762-7). *Sports Med 47(12):2585-2601*. meta-analysis; 9 studies, 223 men aged 18-60, trained and untrained. Finding: 10+ weekly sets per exercise gained a little more strength than fewer than 5 (ES difference 0.18); 5-9 sets sat in between. *Read: full_text, 2026-11-26.*
- **`androulakis2020_min_dose`** Androulakis-Korakakis P, Fisher JP, Steele J (2020). [The minimum effective training dose required to increase 1RM strength in resistance-trained men: a systematic review and meta-analysis](https://doi.org/10.1007/s40279-019-01236-0). *Sports Med 50(4):751-765*. meta-analysis; resistance-trained men. Finding: One set of 6-12 reps at about 70-85% 1RM, 2-3 times a week, raised 1RM strength over 8-12 weeks. *Read: abstract, 2026-11-26.*
- **`lopez2021_load`** Lopez P, Radaelli R, Taaffe DR, et al. (2021). [Resistance training load effects on muscle hypertrophy and strength gain: systematic review and network meta-analysis](https://doi.org/10.1249/MSS.0000000000002585). *Med Sci Sports Exerc 53(6):1206-1216*. meta-analysis; 28 studies, 747 healthy adults, sets to volitional failure. Finding: Muscle growth was the same with low (>15RM), moderate (9-15RM) and high (<=8RM) loads; strength gains were larger with high loads. *Read: abstract, 2026-11-26.*
- **`refalo2023_failure`** Refalo MC, Helms ER, Trexler ET, Hamilton DL, Fyfe JJ (2023). [Influence of resistance training proximity-to-failure on skeletal muscle hypertrophy: a systematic review with meta-analysis](https://doi.org/10.1007/s40279-022-01784-y). *Sports Med 53(3):649-665*. meta-analysis; 15 studies, healthy adults, trained and untrained. Finding: Sets to failure gave at most a trivial growth advantage over stopping short (ES 0.19); no evidence failure itself is superior. *Read: full_text, 2026-11-26.*
- **`robinson2024_rir`** Robinson ZP, Pelland JC, Remmert JF, et al. (2024). [Exploring the dose-response relationship between estimated resistance training proximity to failure, strength gain, and muscle hypertrophy: a series of meta-regressions](https://doi.org/10.1007/s40279-024-02069-2). *Sports Med 54(9):2209-2231*. meta-analysis; meta-regressions adjusted for training status, load and volume. Finding: Muscle growth improved as sets ended closer to failure; strength gains were similar across a wide range of reps in reserve. *Read: abstract, 2026-11-26.*
- **`grgic2022_failure`** Grgic J, Schoenfeld BJ, et al. (2022). [Effects of resistance training performed to repetition failure or non-failure on muscular strength and hypertrophy: a systematic review and meta-analysis](https://doi.org/10.1016/j.jshs.2021.01.007). *J Sport Health Sci 11(2):202-211*. meta-analysis; 15 studies, young adults. Finding: Training to failure was not needed for strength or size (strength ES -0.09, size ES 0.22); trained lifters saw a small size benefit (ES 0.15). *Read: abstract, 2026-11-26.*
- **`singer2024_rest`** Singer A, Wolf M, Generoso L, et al. (2024). [Give it a rest: a systematic review with Bayesian meta-analysis on the effect of inter-set rest interval duration on muscle hypertrophy](https://doi.org/10.3389/fspor.2024.1429789). *Front Sports Act Living 6:1429789*. meta-analysis; 9 randomised studies, healthy adults (mostly untrained). Finding: Resting more than 60 s gave a small growth benefit; beyond 90 s no appreciable difference. *Read: abstract, 2026-11-26.*
- **`iversen2021_time`** Iversen VM, Norum M, Schoenfeld BJ, et al. (2021). [No time to lift? Designing time-efficient training programs for strength and hypertrophy: a narrative review](https://doi.org/10.1007/s40279-021-01490-1). *Sports Med 51(10):2079-2095*. narrative-review; people with little training time, mostly untrained or recreational. Finding: Weekly volume matters more than frequency; at least 4 sets per muscle a week at 6-15RM; supersets roughly halve session time while keeping volume. *Read: full_text, 2026-11-26.*
- **`nunes2021_order`** Nunes JP, Grgic J, Cunha PM, et al. (2021). [What influence does resistance exercise order have on muscular strength gains and muscle hypertrophy? A systematic review and meta-analysis](https://doi.org/10.1080/17461391.2020.1733672). *Eur J Sport Sci 21(2):149-157*. meta-analysis; 11 studies of good-to-excellent quality. Finding: Strength gains were largest in the exercises done first (multi-joint first favoured multi-joint lifts, ES 0.32); order did not change muscle growth. *Read: abstract, 2026-11-26.*
- **`ramoscampo2024_split`** Ramos-Campo DJ, Benito-Peinado PJ, Andreu-Caravaca L, et al. (2024). [Efficacy of split versus full-body resistance training on strength and muscle growth: a systematic review with meta-analysis](https://doi.org/10.1519/JSC.0000000000004774). *J Strength Cond Res 38(7):1330-1340*. meta-analysis; 14 studies, 392 healthy adults. Finding: With weekly volume equated, split and full-body routines gave the same strength and muscle growth. *Read: abstract, 2026-11-26.*
- **`acsm2009_progression`** Ratamess NA, Alvar BA, Evetoch TK, et al. (American College of Sports Medicine) (2009). [Progression models in resistance training for healthy adults](https://doi.org/10.1249/MSS.0b013e3181915670). *Med Sci Sports Exerc 41(3):687-708*. position-stand; healthy adults, novice to advanced. Finding: Novices 8-12RM, advanced emphasise 1-6RM with 3-5 min rest; hypertrophy 6-12RM with 1-2 min; add 2-10% load once reps exceed the target by 1-2 on two sessions. *Read: full_text, 2026-11-26.*
- **`garber2011_acsm`** Garber CE, Blissmer B, Deschenes MR, et al. (American College of Sports Medicine) (2011). [Quantity and quality of exercise for developing and maintaining cardiorespiratory, musculoskeletal, and neuromotor fitness in apparently healthy adults: guidance for prescribing exercise](https://doi.org/10.1249/MSS.0b013e318213fefb). *Med Sci Sports Exerc 43(7):1334-1359*. position-stand; apparently healthy adults. Finding: Resistance exercise for each major muscle group on 2-3 days a week, with about 48 h between sessions for the same muscle group. *Read: abstract, 2026-11-26. 48 h spacing read in a secondary summary (Kravitz, UNM), not in the abstract.*
- **`who2020_guidelines`** Bull FC, Al-Ansari SS, Biddle S, et al. (2020). [World Health Organization 2020 guidelines on physical activity and sedentary behaviour](https://doi.org/10.1136/bjsports-2020-102955). *Br J Sports Med 54(24):1451-1462*. guideline; all ages, including older adults and people with chronic conditions. Finding: Adults: muscle-strengthening work for all major muscle groups on 2 or more days a week; older adults add balance and strength 3+ days. *Read: full_text, 2026-11-26.*
- **`helms2016_rir`** Helms ER, Cronin J, Storey A, Zourdos MC (2016). [Application of the repetitions in reserve-based rating of perceived exertion scale for resistance training](https://doi.org/10.1519/SSC.0000000000000218). *Strength Cond J 38(4):42-49*. narrative-review; novice and experienced lifters. Finding: Reps in reserve (RIR) is a practical way to set effort: hypertrophy 6-12 reps at 0-2 RIR, main lifts mostly 2-4 RIR. *Read: full_text, 2026-11-26.*
- **`bell2023_deload`** Bell L, Strafford BW, Coleman M, et al. (2023). [Integrating deloading into strength and physique sports training programmes: an international Delphi consensus approach](https://doi.org/10.1186/s40798-023-00633-0). *Sports Med Open 9:87*. consensus; expert strength and physique coaches (Delphi panel). Finding: A deload is a period of reduced training stress to shed physical and mental fatigue, cutting sets, reps or days; it can be planned into each training cycle (every 4-8 weeks, as a precaution) or taken when the athlete feels worn out, and how often depends partly on how the athlete responds. Background: ~7 days every 4-6 weeks is common practice; a taper before competition lasts ~7 days with the last session 4 ± 2 days before. *Read: full_text, 2026-11-30. the 4-6 week interval and the taper timing are the paper's background; 'every 4-8 weeks' and 'depends on how the athlete responds' are from its results and discussion.*
- **`travis2020_taper`** Travis SK, Mujika I, Gentles JA, Stone MH, Bazyler CD (2020). [Tapering and Peaking Maximal Strength for Powerlifting Performance: A Review](https://doi.org/10.3390/sports8090125). *Sports 8(9):125*. systematic-review; strength athletes (powerlifters, weightlifters) and trained adults; studies of tapers before maximal strength tests. Finding: Tapers in the studies lasted 7, 14 or 28 days and cut volume by 31.6-71.9%; small-to-moderate cuts (~30 to 50%) did best, particularly over 2 weeks, while weights stayed heavy or changed little. Stopping training for up to 7 days kept strength; more than 14 days off risked detraining. *Read: full_text, 2026-11-30. systematic review (PRISMA); introduction, methods, results and discussion read, the conclusions only in summary.*
- **`bosquet2013_cessation`** Bosquet L, Berryman N, Dupuy O, et al. (2013). [Effect of training cessation on muscular performance: a meta-analysis](https://doi.org/10.1111/sms.12047). *Scand J Med Sci Sports 23(3):e140-e149*. meta-analysis; 103 studies; trained and untrained, young and older. Finding: Stopping training reduces strength (max force SMD -0.46), more the longer the break, and more after 65. *Read: abstract, 2026-11-26.*
- **`spiering2021_maintenance`** Spiering BA, Mujika I, Sharp MA, Foulis SA (2021). [Maintaining physical performance: the minimal dose of exercise needed to preserve endurance and strength over time](https://doi.org/10.1519/JSC.0000000000003964). *J Strength Cond Res 35(5):1449-1458*. narrative-review; general and older populations. Finding: Strength and size hold for up to 32 weeks on 1 session a week, 1 set per exercise, if load stays high; older adults may need 2 sessions and 2-3 sets. *Read: abstract, 2026-11-26.*
- **`schumann2022_concurrent`** Schumann M, Feuerbacher JF, Sünkeler M, et al. (2022). [Compatibility of concurrent aerobic and strength training for skeletal muscle size and function: an updated systematic review and meta-analysis](https://doi.org/10.1007/s40279-021-01587-7). *Sports Med 52(3):601-612*. meta-analysis; 43 studies, healthy adults. Finding: Adding aerobic training did not blunt muscle growth or maximal strength; explosive strength was blunted (SMD -0.28), more in the same session. *Read: abstract, 2026-11-26.*
- **`wilson2012_concurrent`** Wilson JM, Marin PJ, Rhea MR, et al. (2012). [Concurrent training: a meta-analysis examining interference of aerobic and resistance exercises](https://doi.org/10.1519/JSC.0b013e31823a3e2d). *J Strength Cond Res 26(8):2293-2307*. meta-analysis; 21 studies. Finding: Running (not cycling) alongside lifting reduced growth and strength gains, more with frequent and long endurance sessions. *Read: abstract, 2026-11-26.*
- **`fragala2019_older`** Fragala MS, Cadore EL, Dorgo S, et al. (National Strength and Conditioning Association) (2019). [Resistance training for older adults: position statement from the National Strength and Conditioning Association](https://doi.org/10.1519/JSC.0000000000003230). *J Strength Cond Res 33(8):2019-2052*. position-stand; older adults. Finding: Older adults should do individualised, progressive resistance training; it counters age-related loss of strength and function. *Read: abstract, 2026-11-26.*
- **`morton2018_protein`** Morton RW, Murphy KT, McKellar SR, et al. (2018). [A systematic review, meta-analysis and meta-regression of the effect of protein supplementation on resistance training-induced gains in muscle mass and strength in healthy adults](https://doi.org/10.1136/bjsports-2017-097608). *Br J Sports Med 52(6):376-384*. meta-analysis; 49 RCTs, 1863 healthy adults. Finding: Gains in lean mass plateaued above about 1.6 g protein per kg per day (95% CI up to 2.2). *Read: full_text, 2026-11-26.*
- **`walsh2021_sleep`** Walsh NP, Halson SL, Sargent C, et al. (2021). [Sleep and the athlete: narrative review and 2021 expert consensus recommendations](https://doi.org/10.1136/bjsports-2020-102025). *Br J Sports Med 55(7):356-368*. consensus; athletes (expert consensus). Finding: Sleep needs are individual: a one-size 7-9 hours is unlikely ideal; protect habitual sleep and plan around the athlete's own needs. *Read: abstract, 2026-11-26.*
- **`plews2013_hrv`** Plews DJ, Laursen PB, Stanley J, et al. (2013). [Training adaptation and heart rate variability in elite endurance athletes: opening the door to effective monitoring](https://doi.org/10.1007/s40279-013-0071-8). *Sports Med 43:773-781*. narrative-review; elite endurance athletes. Finding: HRV is useful for monitoring adaptation when read with appropriate averaging, not from single-day values. *Read: abstract, 2026-11-26.*
- **`acog2020_804`** American College of Obstetricians and Gynecologists, Committee on Obstetric Practice (2020). [Physical activity and exercise during pregnancy and the postpartum period: ACOG Committee Opinion No. 804](https://doi.org/10.1097/AOG.0000000000003772). *Obstet Gynecol 135(4):e178-e188*. guideline; pregnant and postpartum women without complications. Finding: Physical activity in pregnancy and after birth is safe and desirable; after birth, activity resumes gradually towards 150 minutes of moderate activity a week, and pelvic floor exercises can begin soon after birth. *Read: abstract, 2026-11-28. the postpartum details (gradual return, pelvic floor exercises soon after birth, 150 min a week) were read in a secondary summary of the opinion (DONA International), not in its full text.*
- **`woodley2020_pfmt`** Woodley SJ, Lawrenson P, Boyle R, Cody JD, Morkved S, Kernohan A, Hay-Smith EJC (2020). [Pelvic floor muscle training for preventing and treating urinary and faecal incontinence in antenatal and postnatal women](https://doi.org/10.1002/14651858.CD007471.pub4). *Cochrane Database Syst Rev 2020(5):CD007471*. systematic-review; 46 trials, 10,832 antenatal and postnatal women. Finding: Pelvic floor training started in pregnancy slightly lowers leaking 3-6 months after birth (high-quality evidence); offered to every woman after birth it is not likely to reduce leaking, and harms were rare (low to moderate quality overall). *Read: abstract, 2026-11-28.*
- **`oppert2021_easo`** Oppert JM, Bellicha A, van Baak MA, et al. (European Association for the Study of Obesity Physical Activity Working Group) (2021). [Exercise training in the management of overweight and obesity in adults: synthesis of the evidence and recommendations from the European Association for the Study of Obesity Physical Activity Working Group](https://doi.org/10.1111/obr.13273). *Obes Rev 22(Suppl 4):e13273*. consensus; adults with overweight or obesity (synthesis of 12 systematic reviews). Finding: Advise 150-200 min a week of at least moderate aerobic exercise for weight and fat loss, and resistance training at moderate-to-high intensity to limit the loss of lean mass during weight loss; tailor the prescription to each person's capacity, corpulence and health. *Read: full_text, 2026-11-28. recommendations table and evidence statements read in full; the closing sections only in summary.*
