"""The programme writer (app/coach/programme_writer.py): what code does with an answer.

Whether the programmes are good is for the evals; here the answers are written by the test.
The first check is the wide one: the planner's own programme, written back as an answer,
passes for very different people, so the frame never refuses a sound programme."""

from __future__ import annotations

import os
import random
from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.coach import plan_service, planner, programme_writer, safety, session_length
from app.coach.plan_brief import SEATED_NOTE, from_notes
from app.coach.programme_writer import (
    BigDay,
    Dose,
    Learned,
    Need,
    Question,
    Questions,
    WriterGaveUp,
    WrittenExercise,
    WrittenPhase,
    WrittenProgramme,
    WrittenWorkout,
)
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import CoachNote, SessionStatus, UserModel
from app.models.goal import GoalKind as G
from app.models.plan import CheckIn
from app.models.profile import PlanningInputs
from app.rulebook import findings

CATALOG = get_catalog()
GYM = ["barbell", "dumbbell", "machine", "cable", "kettlebell", "body only", "bench",
       "pull-up bar"]
MONDAY = date(2027, 1, 4)


def _user(goal: str, kind: G, notes: tuple = (), **kw) -> UserModel:
    base = {"equipment": GYM, "days_per_week": 3, "session_minutes": 60, "age": 34}
    return UserModel(user_id="u", goals=[goal], goal_kind=kind, coach_notes=list(notes),
                     **{**base, **kw})


PEOPLE = {
    "glutes": _user("build my glutes and legs", G.muscle, sex="female"),
    "arms": _user("bigger arms and chest", G.muscle, sex="male"),
    "strength_4_days": _user("a bigger squat", G.strength, days_per_week=4,
                             experience_level="advanced"),
    "six_days": _user("build muscle", G.muscle, days_per_week=6, split_choice="ppl",
                      experience_level="advanced"),
    "one_day": _user("get fitter", G.fitness, days_per_week=1, session_minutes=30),
    "home_beginner": _user("lose fat", G.fat_loss, equipment=["dumbbell", "body only"],
                           experience_level="beginner", session_minutes=30),
    "no_equipment": _user("get fitter", G.fitness, equipment=["body only"],
                          session_minutes=45),
    "older": _user("stay independent", G.health, age=72, experience_level="beginner"),
    "after_birth": _user("get my strength back", G.after_birth, life_stage="after_birth",
                         session_minutes=30),
    "back_after_a_break": _user("build muscle", G.muscle, experience_level="returning"),
    "sore_knee": _user("get stronger", G.strength, injuries=["knee"]),
    "seated": _user("get stronger", G.strength,
                    notes=(CoachNote(kind="condition", text=SEATED_NOTE),)),
    "tired_fridays": _user("get fitter", G.fitness, notes=(CoachNote(
        kind="schedule_note", text="Wiped on Fridays", weekday="friday", effort="lighter"),)),
}


def _draft(user, inputs=None, **kw):
    return planner.generate_plan(user, CATALOG, inputs=inputs, start=kw.pop("start", MONDAY),
                                 brief=from_notes(user.coach_notes), **kw)


def _brief(user, inputs=None, **kw):
    return programme_writer._brief(CATALOG, user, _draft(user, inputs, **kw), inputs, [])


NEED = Need(name="all", because="x", days_a_week=1)


def _as_answer(b) -> WrittenProgramme:
    """The draft's normal week, as the model would write it."""
    week = [w for w in b.draft.blocks[0].weeks if w.index > 0 and not w.is_deload][-1]
    workouts = []
    for s in week.sessions:
        items = []
        for p in s.prescriptions:
            ex = CATALOG.get(p.exercise_id)
            dose: dict = {"sets": p.sets}
            if ex.category == "cardio" and p.superset_group is None:
                intervals = p.sets > 1
                minutes = p.sets * (p.work_seconds + (p.rest_seconds if intervals else 0)) / 60
                dose = {"sets": 1, "minutes": round(minutes), "hard_seconds": p.work_seconds if intervals else None}
            elif p.work_seconds:
                dose["seconds"] = p.work_seconds
            else:
                # The planner pairs a heavy barbell lift when nothing else pairs; a written
                # programme may only pair it lighter.
                least = (programme_writer.HEAVY_REPS if p.superset_group
                         and planner.heavy_barbell(ex) else 1)
                dose |= {"rep_low": max(p.rep_low, least), "rep_high": max(p.rep_high, least),
                         "reps_in_reserve": p.intensity_value}
            items.append(WrittenExercise(exercise=ex.name, serves=["all"], group=p.superset_group, why="x",
                                         **dose))
        workouts.append(WrittenWorkout(day=f"{s.date:%A}", exercises=items))
    return WrittenProgramme(needs=[NEED], idea="x", phases=[
        WrittenPhase(from_week=1, purpose="x", workouts=workouts)])


@pytest.mark.parametrize("who", PEOPLE)
def test_a_sound_programme_is_never_refused(who):
    b = _brief(PEOPLE[who], from_day=date(2026, 12, 31), start=None)
    plan, problems = programme_writer.build(b, _as_answer(b))
    assert problems == []
    before, after = b.draft.all_sessions(), plan.all_sessions()
    assert [s.date for s in after] == [s.date for s in before]
    assert [s.id for s in after] == [s.id for s in before]
    assert all(s.warm_up is not None for s in after)
    if who == "seated":
        assert all(ex.seated for ex in b.names.values())


@pytest.mark.parametrize("day", range(28, 35))
def test_the_first_workout_stays_on_the_day_they_can_start(day):
    start = date(2026, 12, 1) + timedelta(days=day - 1)
    b = _brief(PEOPLE["arms"], from_day=start, start=None, start_today=True)
    plan, _ = programme_writer.build(b, _as_answer(b))
    dates = [s.date for s in plan.all_sessions()]
    assert dates == [s.date for s in b.draft.all_sessions()]
    # The programme's own days can differ from the draft's: the first one still stands.
    answer = _as_answer(b)
    for w, d in zip(answer.phases[0].workouts, ("Tuesday", "Thursday", "Saturday"), strict=True):
        w.day = d
    plan, _ = programme_writer.build(b, answer)
    if b.draft.blocks[0].weeks[0].index == 0:
        assert plan.all_sessions()[0].date == dates[0]


def _e(name, sets=3, low=8, high=12, **kw):
    dose = {} if kw.keys() & {"seconds", "minutes"} else {"rep_low": low, "rep_high": high}
    return WrittenExercise(**{"exercise": name, "sets": sets, "why": "For you",
                              "serves": ["all"], **dose, **kw})


def _programme(*days, later=None) -> WrittenProgramme:
    phases = [WrittenPhase(from_week=1, purpose="Start", workouts=[
        WrittenWorkout(day=d, exercises=x) for d, x in days])]
    if later:
        phases.append(WrittenPhase(from_week=later[0], purpose="Next", workouts=[
            WrittenWorkout(day=d, exercises=x) for d, x in later[1]]))
    return WrittenProgramme(needs=[NEED], idea="Built around you", phases=phases)


def _glutes(day="Friday"):
    return [("Monday", [_e("Barbell Hip Thrust", 5), _e("Goblet Squat"), _e("Lat Pulldown"),
                        _e("Dead Bug", 2)]),
            ("Wednesday", [_e("Romanian Deadlift"), _e("Hip Abduction Machine", low=12, high=15),
                           _e("Dumbbell Bench Press"), _e("Seated Cable Row", 2)]),
            (day, [_e("Barbell Hip Thrust", 5), _e("Leg Press"), _e("Plank", seconds=40),
                   _e("Incline Dumbbell Press", 2)])]


def test_the_written_programme_is_the_one_they_get():
    later = _glutes()
    later[1][1][2] = _e("Seated Dumbbell Shoulder Press")
    b = _brief(PEOPLE["glutes"])
    plan, problems = programme_writer.build(b, _programme(*_glutes(), later=(3, later)))
    assert problems == []
    weeks = plan.blocks[0].weeks
    names = [[p.display_name for p in w.sessions[1].prescriptions] for w in weeks]
    assert names[0][2] == names[1][2] == "Dumbbell Bench Press"
    assert {n[2] for n in names[2:]} == {"Seated Dumbbell Shoulder Press"}
    assert weeks[0].sessions[0].prescriptions[0].sets == 5
    assert weeks[-1].is_deload and weeks[-1].sessions[0].prescriptions[0].sets < 5
    assert all(p.rest_seconds for s in plan.all_sessions() for p in s.prescriptions)
    assert plan.all_sessions()[0].prescriptions[0].guess_kg
    volume = safety.weekly_volume(plan, CATALOG)[1]
    drafted = safety.weekly_volume(b.draft, CATALOG)[1]
    assert volume["glutes"] > drafted["glutes"]


def test_a_day_they_keep_for_something_else_is_free():
    yoga = PlanningInputs(recurring_events=[
        {"weekday": "wednesday", "activity": "yoga", "minutes": 60, "intensity": "easy",
         "muscles": []}])
    b = _brief(PEOPLE["glutes"], yoga)
    _, problems = programme_writer.build(b, _programme(*_glutes()))
    assert any("own day" in p for p in problems)


@pytest.mark.parametrize(("who", "change", "says"), [
    ("glutes", lambda d: d.append(("Sunday", [_e("Plank", seconds=30)])),
     "4 workouts, it takes 1 to 3"),
    ("glutes", lambda d: d[0][1].append(_e("Moon Press")), "Moon Press is not in the list"),
    ("glutes", lambda d: d[0][1].append(_e("Goblet Squat")), "there twice"),
    ("glutes", lambda d: d[0][1].append(_e("Plank")), "is held: give seconds"),
    ("glutes", lambda d: d[0][1].extend([_e("Leg Press", 9), _e("Leg Extensions", 9)]), "minutes, over their"),
    ("no_equipment", lambda d: None, "Barbell Hip Thrust is not in the list"),
], ids=["days", "unknown", "twice", "held", "too_long", "equipment"])
def test_what_is_wrong_goes_back_in_words(who, change, says):
    days = _glutes()
    change(days)
    _, problems = programme_writer.build(_brief(PEOPLE[who]), _programme(*days))
    assert any(says in p for p in problems), problems


class Scripted:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def complete_json(self, **kw):
        self.asked.append(kw)
        return self.answers.pop(0), SimpleNamespace(cost_usd=0.01)


def test_a_refused_answer_is_fixed_and_never_replaces_the_draft_unfixed():
    user = PEOPLE["glutes"]
    draft = _draft(user)
    kept = draft.model_dump()
    bad, good = _programme(*_glutes(), _glutes()[0]), _programme(*_glutes())
    gw = Scripted(bad, None, good)
    out = programme_writer.write(gw, CATALOG, user, draft)
    assert out.tries == 3 and out.cost_usd == pytest.approx(0.03)
    assert "it takes 1 to 3" in gw.asked[1]["messages"][-1]["content"]
    with pytest.raises(WriterGaveUp):
        programme_writer.write(Scripted(bad, bad, bad), CATALOG, user, draft)
    assert draft.model_dump() == kept


def test_the_model_reads_what_they_said_and_only_what_they_can_do():
    user = _user("ski without sore legs", G.fitness, injuries=["shoulder"],
                 equipment=["dumbbell", "body only"],
                 notes=(CoachNote(kind="other_activity", text="Runs twice a week"),))
    gw = Scripted(None, None, None)
    with pytest.raises(WriterGaveUp):
        programme_writer.write(gw, CATALOG, user, _draft(user), words="My knees burn on skis")
    ask = gw.asked[0]["messages"][0]["content"]
    assert "ski without sore legs" in ask and "Runs twice a week" in ask
    assert "My knees burn on skis" in ask
    listed = gw.asked[0]["system"].split("The exercises this person can do")[1]
    assert "Goblet Squat" in listed
    assert "Leg Press" not in listed and "Seated Dumbbell Shoulder Press" not in listed


def test_the_prompt_opens_the_same_for_everyone_and_shows_the_best_known_exercises():
    briefs = [_brief(PEOPLE[who]) for who in ("glutes", "older")]
    shared = os.path.commonprefix([programme_writer._system(b) for b in briefs])
    assert findings.text() in shared
    for b in briefs:
        for line in programme_writer._choices_text(b).splitlines():
            assert len(line.split("; ")) <= programme_writer.SHOWN_PER_MUSCLE


def test_what_is_a_coachs_call_is_advice_and_never_refused():
    """Fewer workouts, two days in a row, a muscle group left out: no finding forbids it, so
    it is the model's to decide for this person."""
    b = _brief(PEOPLE["glutes"])
    days = _glutes()
    days[1][1].pop(2)
    plan, problems = programme_writer.build(b, _programme(days[0], ("Tuesday", days[1][1])))
    assert problems == [] and plan is not None
    weeks = [w for w in plan.blocks[0].weeks if w.index > 0]
    assert all([f"{s.date:%a}" for s in w.sessions] == ["Mon", "Tue"] for w in weeks)
    assert "yours to weigh" in programme_writer._frame(b)
    assert "Balance work" in programme_writer._frame(_brief(PEOPLE["older"]))
    assert "Balance work" not in programme_writer._frame(b)


def test_the_model_knows_the_walks_the_app_already_asks_for():
    walks = planner.walking_target(_draft(PEOPLE["older"]))
    assert walks and f"{walks[0]} minutes a week growing to {walks[1]}" in (
        programme_writer._frame(_brief(PEOPLE["older"])))
    assert "brisk walks" not in programme_writer._frame(_brief(PEOPLE["glutes"]))


def _names_by_day(out):
    return [[e.exercise for e in w.exercises] for w in out.phases[0].workouts]


def test_too_long_is_trimmed_before_anything_is_dropped():
    """What the coach chose, and told them, stays: the small last exercise is not the first
    to go when a workout is too long, nor what makes room for more sets."""
    user = _user("not fall", G.health, age=71, days_per_week=2, session_minutes=40,
                 equipment=["dumbbell", "body only"], experience_level="beginner")
    needs = [Need(name="legs", because="x", sets_a_week=14, days_a_week=2),
             Need(name="balance", because="x", sets_a_week=6, days_a_week=2)]
    both = {"serves": ["legs", "balance"]}
    out = WrittenProgramme(needs=needs, idea="x", phases=[WrittenPhase(
        from_week=1, purpose="x", workouts=[
            WrittenWorkout(day="Monday", exercises=[
                _e("Goblet Squat", 4, **both), _e("One-Arm Dumbbell Row", 4, serves=["legs"]),
                _e("Dumbbell Step-Up", 4, **both), _e("Incline Push-Up", 4, serves=["legs"]),
                _e("Brisk Walk", 1, minutes=15, serves=["balance"]),
                _e("Single-Leg Balance", 2, seconds=40, serves=["balance"])]),
            WrittenWorkout(day="Thursday", exercises=[
                _e("Split Squat with Dumbbells", 4, **both),
                _e("Seated Dumbbell Shoulder Press", 4, serves=["legs"]),
                _e("Single Leg Glute Bridge", 4, **both),
                _e("Heel-to-Toe Walk", 2, seconds=40, serves=["balance"])])])])
    fixed, plan = _settled(user, out)
    assert _names_by_day(fixed) == _names_by_day(out)
    walk = next(e for e in fixed.phases[0].workouts[0].exercises if e.minutes)
    assert 5 <= walk.minutes < 15
    assert all(not session_length.is_over(s.estimated_minutes, 40) for s in plan.all_sessions())


def _settled(user, out):
    b = _brief(user)
    out = programme_writer.settled(b, out)
    plan, problems = programme_writer.build(b, out)
    assert problems == []
    return out, plan


def _sets(out, need):
    return sum((e.by_the_end or e).sets for w in out.phases[-1].workouts for e in w.exercises
               if need in e.serves)


def test_the_code_gives_the_first_need_its_amount_and_takes_it_where_it_matters_least():
    out = _programme(*_glutes())
    out.needs = [Need(name="hips", because="x", sets_a_week=16, days_a_week=2), NEED]
    for w in out.phases[0].workouts:
        for e in w.exercises:
            if e.exercise in ("Barbell Hip Thrust", "Romanian Deadlift"):
                e.serves, e.sets = ["hips"], 3
        w.exercises += [_e("Dumbbell Biceps Curl", 5), _e("Side Lateral Raise", 5)]
    before = _sets(out, "all")
    user = PEOPLE["glutes"].model_copy(update={"session_minutes": 45})
    fixed, plan = _settled(user, out)
    assert _sets(fixed, "hips") >= 16 * programme_writer.NEED_REACHED
    assert _sets(fixed, "all") < before
    assert all(s.estimated_minutes <= 49 for s in plan.all_sessions())


def test_a_need_nobody_works_on_goes_back_and_a_feeling_is_not_counted():
    out = _programme(*_glutes())
    out.needs = [NEED, Need(name="power", because="x", sets_a_week=4, days_a_week=1)]
    _, problems = programme_writer.build(_brief(PEOPLE["glutes"]), out)
    assert problems == ['no exercise serves the need "power"']
    out.needs[-1] = Need(name="stays fun", because="x", days_a_week=3)
    _settled(PEOPLE["glutes"], out)


def test_a_target_their_time_cannot_hold_becomes_what_it_reaches():
    out = _programme(*_glutes())
    out.needs = [Need(name="all", because="x", sets_a_week=90, days_a_week=3)]
    fixed, _ = _settled(PEOPLE["glutes"], out)
    assert _sets(fixed, "all") >= fixed.needs[0].sets_a_week > _sets(out, "all")


def test_a_circuit_too_long_loses_a_round():
    """One set out of a round saves no time: the whole round goes."""
    names = ["Goblet Squat", "Dumbbell Bench Press", "Seated Cable Row", "Lat Pulldown"]
    days = [(d, [_e(n, 4, group="A") for n in names]) for d in ("Monday", "Wednesday", "Friday")]
    _, plan = _settled(PEOPLE["glutes"].model_copy(update={"session_minutes": 20}),
                       _programme(*days))
    assert {len(s.prescriptions) for s in plan.blocks[0].weeks[-1].sessions} == {4}


def test_a_run_in_many_short_efforts_is_not_too_many_sets():
    presc = _draft(PEOPLE["glutes"]).blocks[0].weeks[1].sessions[0].prescriptions[0]
    run = next(e for e in CATALOG.all() if e.name == "Treadmill Run")
    b = _brief(PEOPLE["glutes"])
    for ex, refused in ((run, False), (CATALOG.get(presc.exercise_id), True)):
        plan = b.draft.model_copy(deep=True)
        plan.blocks[0].weeks[1].sessions[0].prescriptions[0] = presc.model_copy(
            update={"exercise_id": ex.id, "sets": 12})
        kinds = {i.kind for i in programme_writer._unsafe(b, plan)}
        assert ("session_sets" in kinds) is refused


def test_a_small_exercise_never_opens_a_written_workout():
    curl, press = _e("Seated Leg Curl"), _e("Leg Press", group="A")
    row = _e("Seated Cable Row", group="A")
    out, _ = _settled(PEOPLE["glutes"], _programme(("Monday", [curl, press, row]),
                                    ("Wednesday", [_e("Plank", seconds=40), _e("Goblet Squat")]),
                                    ("Friday", [_e("Goblet Squat"), _e("Seated Leg Curl")])))
    assert _names_by_day(out) == [["Leg Press", "Seated Cable Row", "Seated Leg Curl"],
                                  ["Goblet Squat", "Plank"], ["Goblet Squat", "Seated Leg Curl"]]


def test_a_small_exercise_they_said_matters_most_may_open_the_workout():
    b = _brief(PEOPLE["glutes"])
    b = replace(b, constraints=replace(b.constraints, priority_ids=("seated_leg_curl",)))
    written = _programme(("Monday", [_e("Seated Leg Curl"), _e("Leg Press")]))
    assert _names_by_day(programme_writer._big_lift_first(b, written)) == [
        ["Seated Leg Curl", "Leg Press"]]


def test_a_paired_deadlift_is_done_on_its_own():
    days = _glutes()
    days[1][1][0] = _e("Barbell Deadlift", low=5, high=5, group="A")
    days[1][1][1].group = "A"
    _, plan = _settled(PEOPLE["glutes"], _programme(*days))
    wednesday = plan.blocks[0].weeks[0].sessions[1].prescriptions
    assert wednesday[0].superset_group is None and wednesday[1].superset_group is None


@pytest.mark.parametrize("who", PEOPLE)
def test_whatever_the_sums_everyone_gets_a_programme(who):
    """A programme with its sets all wrong comes out within their time, safe and whole."""
    chance = random.Random(who)
    b = _brief(PEOPLE[who])
    out = _as_answer(b)
    out.needs = [Need(name=n, because="x", sets_a_week=s, days_a_week=1)
                 for n, s in (("first", 14), ("second", 8), ("rest", 6))]
    for w in out.phases[0].workouts:
        for e in w.exercises:
            e.serves = [chance.choice(["first", "second", "rest"])]
            e.sets = e.sets if e.minutes else chance.randint(1, 6)
    out.phases[0].workouts[0].exercises[0].serves = ["first", "second", "rest"]
    _, problems = programme_writer.build(b, programme_writer.settled(b, out))
    assert problems == []


def test_long_efforts_are_written_as_asked():
    days = _glutes()
    days[2][1].append(_e("Outdoor Run", 1, minutes=20, hard_seconds=240))
    b = _brief(PEOPLE["glutes"])
    plan, _ = programme_writer.build(b, _programme(*days))
    run = plan.blocks[0].weeks[-2].sessions[2].prescriptions[-1]
    assert (run.sets, run.work_seconds, run.rest_seconds) == (3, 240, 120)


def test_the_programme_ends_on_the_day_they_named():
    today = date(2026, 12, 23)
    gw = Scripted(BigDay(what="ski season", date=date(2027, 2, 3)), BigDay(what="a race"), None)
    day = programme_writer.big_day(gw, "Ski season starts in six weeks", today)
    assert day.peak and "23 December 2026" in gw.asked[0]["messages"][0]["content"]
    assert programme_writer.big_day(gw, "x", today) is None
    assert programme_writer.big_day(gw, "x", today) is None
    repo, user = InMemoryRepository(), PEOPLE["glutes"].model_copy(update={"user_id": "ski"})
    repo.save_user_model(user)
    plan = plan_service.create_plan(repo, CATALOG, user, start=date(2026, 12, 28), ahead=(day,))
    weeks = plan.blocks[0].weeks
    assert len(weeks) == 6 and weeks[-1].is_deload
    assert all(s.date < day.date or s.date > day.date for s in plan.all_sessions())
    assert "ski season on 2027-02-03" in programme_writer._person(
        programme_writer._brief(CATALOG, user, plan, None, []), [], "")


def test_an_exercise_builds_up_over_the_weeks_and_can_be_lowered_slowly():
    days = _glutes()
    days[0][1][1] = _e("Goblet Squat", 2, 12, 15, lower_seconds=4,
                       by_the_end=Dose(sets=3, rep_low=20, rep_high=25))
    days[2][1][2] = _e("Plank", seconds=30, by_the_end=Dose(sets=3, seconds=60))
    plan, problems = programme_writer.build(_brief(PEOPLE["glutes"]), _programme(*days))
    assert problems == []
    weeks = plan.blocks[0].weeks
    squats = [w.sessions[0].prescriptions[1] for w in weeks if not w.is_deload]
    assert (squats[0].sets, squats[0].rep_low, squats[0].rep_high) == (2, 12, 15)
    assert (squats[-1].sets, squats[-1].rep_low, squats[-1].rep_high) == (3, 20, 25)
    lows = [p.rep_low for p in squats]
    assert lows == sorted(lows) and len(set(lows)) > 2
    assert {p.tempo for p in squats} == {"4-0-1"}
    planks = [w.sessions[2].prescriptions[2].work_seconds for w in weeks if not w.is_deload]
    assert planks[0] == 30 and planks[-1] == 60
    days[2][1][2].by_the_end = Dose(sets=3, rep_low=10)
    _, problems = programme_writer.build(_brief(PEOPLE["glutes"]), _programme(*days))
    assert any("the same way" in p for p in problems)


def test_added_sets_stop_where_the_time_or_a_safe_week_is_full():
    """What a week can hold is a sum, so the code stops the build-up there instead of
    sending the programme back."""
    days = _glutes()
    for name, exercises in days:
        for e in exercises:
            if e.rep_low:
                e.by_the_end = Dose(sets=6, rep_low=e.rep_low + 2, rep_high=e.rep_high + 2)
    b = _brief(PEOPLE["glutes"].model_copy(update={"session_minutes": 45}))
    plan, problems = programme_writer.build(b, _programme(*days))
    assert problems == []
    normal = [w for w in plan.blocks[0].weeks if w.index > 0 and not w.is_deload]
    sets = [sum(p.sets for s in w.sessions for p in s.prescriptions) for w in normal]
    assert sets[0] < sets[-1] and sets[0] == min(sets)
    first, last = normal[0].sessions[0], normal[-1].sessions[0]
    assert last.prescriptions[0].rep_low == first.prescriptions[0].rep_low + 2


def test_a_lighter_week_never_has_more_cardio_than_the_one_before():
    days = _glutes()
    days[0][1].append(_e("Brisk Walk", 1, minutes=10, by_the_end=Dose(sets=1, minutes=40)))
    b = _brief(PEOPLE["glutes"].model_copy(update={"session_minutes": 55}))
    plan, _ = programme_writer.build(b, _programme(*days))
    walks = [(w.is_deload, w.sessions[0].prescriptions[-1].work_seconds)
             for w in plan.blocks[0].weeks if w.index > 0]
    lighter = next(i for i, (easy, _) in enumerate(walks) if easy)
    assert walks[lighter][1] <= walks[lighter - 1][1] < 40 * 60


def test_nothing_in_a_lighter_week_goes_near_the_limit():
    days = _glutes()
    days[2][1][1] = _e("Leg Press", reps_in_reserve=0)
    plan, problems = programme_writer.build(_brief(PEOPLE["glutes"]), _programme(*days))
    assert problems == []
    last = {w.is_deload: w.sessions[2].prescriptions[1].intensity_value
            for w in plan.blocks[0].weeks}
    assert last[False] == 0 and last[True] == 2


def test_the_days_before_the_first_monday_follow_the_written_days_too():
    user = PEOPLE["strength_4_days"]
    b = _brief(user, from_day=date(2026, 12, 31), start=None)
    assert [f"{b.draft.all_sessions()[i].date:%a}" for i in (0, 1)] == ["Thu", "Fri"]
    back, legs = [_e("Lat Pulldown"), _e("Plank", seconds=30)], [_e("Barbell Back Squat")]
    out = _programme(("Monday", back), ("Tuesday", legs), ("Thursday", back), ("Saturday", back))
    plan, problems = programme_writer.build(b, out)
    assert [f"{s.date:%a}" for s in plan.all_sessions()[:2]] == ["Thu", "Sat"]
    assert not any("2026-12-31" in p for p in problems), problems


def test_the_weeks_ahead_are_written_from_what_they_did_and_said():
    user = PEOPLE["glutes"]
    now = _draft(user)
    weeks = now.blocks[0].weeks
    for i, s in enumerate([*weeks[0].sessions, *weeks[1].sessions]):
        s.status = SessionStatus.skipped if i == 2 else SessionStatus.done
    now.blocks[0].check_ins.append(CheckIn(kind="first_week", asked_on=MONDAY,
                                           question="How was it?", said="Too much pressing"))
    early, late = _programme(*_glutes()), _programme(*_glutes())
    late.phases[0].from_week = 3
    gw = Scripted(early, late)
    out = programme_writer.write(gw, CATALOG, user, now, from_week=3)
    after = out.plan.blocks[0].weeks
    assert after[0] == weeks[0] and after[1] == weeks[1]
    assert after[2].sessions[0].prescriptions[0].display_name == "Barbell Hip Thrust"
    ask = gw.asked[0]["messages"][0]["content"]
    assert "Not done: Friday (" in ask and "5 of 6 workouts done" in ask and "Too much pressing" in ask
    assert "the first from week 3" in gw.asked[1]["messages"][-1]["content"]


def _two_weeks_done(user, skipped=()):
    plan = _draft(user)
    for w in plan.blocks[0].weeks[:2]:
        for i, s in enumerate(w.sessions):
            s.status = SessionStatus.skipped if i in skipped else SessionStatus.done
    return plan


def test_the_weeks_ahead_follow_what_the_first_ones_showed():
    user = PEOPLE["glutes"]
    now = _two_weeks_done(user, skipped=(0, 2))
    before = now.model_dump()
    ahead = programme_writer._normal_weeks(
        programme_writer._brief(CATALOG, user, now, None, [], 3), now)[-1]
    hurts = ahead.sessions[1].prescriptions[0].display_name
    real = round(2 * ahead.sessions[1].estimated_minutes)
    showed = Learned(different=["Shorter, says the first week"], workouts_a_week=1, minutes_taken=real, leave_out=[hurts])
    b = programme_writer._brief(CATALOG, user, now, None, [], 3, showed)
    assert now.model_dump() == before
    # The workout they do stays, in half the app's minutes, without what hurts.
    assert b.schedule == [ahead.sessions[1].date.weekday()]
    assert b.window is not None and 0.45 <= b.window / user.session_minutes <= 0.6
    assert "Up to 1 workouts a week" in programme_writer._frame(b)
    assert "- Shorter, says the first week" in programme_writer._person(b, [], "")
    assert hurts.lower() not in b.names
    out = _as_answer(b)
    out.phases[0].from_week = 3
    out = programme_writer.settled(b, out)
    plan, problems = programme_writer.build(b, out)
    assert plan is not None and problems == []
    weeks = plan.blocks[0].weeks
    assert weeks[:2] == now.blocks[0].weeks[:2]
    assert all(len(w.sessions) == 1 for w in weeks[2:])
    assert hurts not in {p.display_name for w in weeks[2:] for s in w.sessions
                         for p in s.prescriptions}


def test_what_they_did_and_said_is_read_before_the_weeks_ahead_are_written():
    user = PEOPLE["glutes"]
    now = _two_weeks_done(user)
    now.blocks[0].check_ins.append(CheckIn(kind="first_week", asked_on=MONDAY,
                                           question="How was it?", said="Love it"))
    gw = Scripted(Learned(), Learned(minutes_taken=70), None)
    assert not programme_writer.learned(gw, CATALOG, user, now, from_week=3).change
    ask = gw.asked[0]["messages"][0]["content"]
    assert "Love it" in ask and "in reserve" in ask
    assert programme_writer.learned(gw, CATALOG, user, now, from_week=3).change
    # An answer that can't be read changes nothing: the weeks stay as they are.
    assert not programme_writer.learned(gw, CATALOG, user, now, from_week=3).change


def test_cardio_the_walks_already_give_needs_no_exercise():
    b = _brief(PEOPLE["older"])
    out = _as_answer(b)
    out.needs.append(Need(name="walking", because="x", minutes_a_week=150, days_a_week=5))
    assert "brisk walks" in programme_writer._frame(b)
    _, problems = programme_writer.build(b, programme_writer.settled(b, out))
    assert not [p for p in problems if "walking" in p]


def test_only_questions_that_matter_are_asked():
    user = PEOPLE["glutes"]
    q = Question(ask="Where do you feel it?", answers=["Hips", "Thighs"], decides="the lead lift")
    ask = programme_writer.questions
    gw = Scripted(Questions(questions=[q] * 5))
    assert ask(gw, CATALOG, user, _draft(user), words="Glutes please") == [q] * 3
    assert "Glutes please" in gw.asked[0]["messages"][0]["content"]
    assert ask(Scripted(None), CATALOG, user, _draft(user)) == []


def test_a_sore_shoulder_is_offered_no_dips_or_presses():
    """A press worked mostly by the triceps still loads the shoulder."""
    b = _brief(_user("build my upper body", G.muscle, injuries=["shoulder"]))
    assert not {"bench dips", "dips, triceps version", "ring dips", "floor press"} & set(b.names)
    # None slips through: any compound push led by the triceps that also works the chest.
    kept_out = safety.REGION_EXERCISES["shoulder"]
    assert not [ex.name for ex in CATALOG.all() if ex.mechanic == "compound"
                and ex.force == "push" and ex.primary_muscles == ["triceps"]
                and "chest" in ex.secondary_muscles
                and ex.movement_pattern not in safety.REGION_PATTERNS["shoulder"]
                and ex.id not in kept_out]


def test_what_they_were_told_is_coming_is_in_the_programme():
    b = _brief(PEOPLE["glutes"])
    b.promised = ["Leg Press", "Hack Squat"]
    plan, problems = programme_writer.build(b, _programme(*_glutes()))
    assert plan is None
    assert problems == ["phase from week 1: they were told Hack Squat is coming, and it's missing"]
    assert "they were told these are coming" in programme_writer._system(b).lower()
    # Nor is one taken out to save time.
    small = _programme(("Monday", [_e("Barbell Hip Thrust"), _e("Leg Press", 2), _e("Dead Bug", 2)]))
    left = [_names_by_day(o)[0] for o in programme_writer._dropped(b, small, None)]
    assert left == [["Barbell Hip Thrust", "Leg Press"]]
