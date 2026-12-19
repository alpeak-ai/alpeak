"""Journey — "it still fits your ~30 min" when the workout says 44 (DESIGN.md §7, §8).

The live failure on 0.36.0: a tester asked the coach to add an exercise to their next workout.
The coach did, and said it still fit their ~30 minute window; the workout detail estimated
44 minutes. The coach guessed the length itself: the server only warned past 125% of the
window, only for some kinds of change, and only from the length they typed at intake (not
the one their data says).

Now the length comes from the plan with the change applied, the same number the workout
shows (app/coach/session_length.py). Going over is the athlete's call: the coach is told
the numbers and which exercise would bring it back in, the card shows the length, the
chips offer the drop, and a reply that still says "it fits" gets the server's line.
"""

from __future__ import annotations

from datetime import date

from app import clock
from app.coach import quick_replies, session_length
from app.coach.schemas import AdaptPreviewOut
from app.coach.tools import for_model

from .harness import Scenario

FITS_REPLY = (
    "Done: I added lateral raises and curls at the end of your next workout. It still fits "
    "within your ~30 min window. Tap Apply to lock it in."
)


def _setup(s: Scenario, minutes: int | None = 30) -> tuple[dict, dict]:
    s.connect_garmin()
    s.declare_intake(session_minutes=minutes)
    plan = s.build_plan()
    upcoming = [x for x in s.sessions(plan) if x["date"] >= clock.today().isoformat()]
    return plan, upcoming[0]


def _add(s: Scenario, session: dict, *names: str) -> dict:
    return s.coach_tool("propose_plan_change", {"ops": [{
        "action": "add_exercise", "session_id": session["id"],
        "exercises": [{"exercise": n, "sets": 4, "rep_low": 10, "rep_high": 12} for n in names],
    }]})


def _names(s: Scenario, muscle: str) -> str:
    found = s.coach_tool("find_exercises", {"muscle": muscle, "limit": 5})
    return found["exercises"][0]["exercise"]


def test_an_added_exercise_that_runs_over_is_flagged_with_the_workout_number(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    plan, nxt = _setup(s)
    added = [_names(s, "shoulders"), _names(s, "biceps")]
    out = _add(s, nxt, *added)
    assert out["ok"] and out["applicable"], out

    (over,) = out["over_time"]
    assert over["session_id"] == nxt["id"] and over["window_minutes"] == 30
    assert over["minutes"] > 30 + session_length.GRACE_MINUTES
    # The drop offered is never the main lift or what the athlete just asked for.
    drops = [d["exercise"] for d in over["drop_options"]]
    assert drops and not set(drops) & set(added)
    assert nxt["prescriptions"][0]["display_name"] not in drops

    # The coach reads the numbers and what to do with them.
    seen = for_model("propose_plan_change", out)
    assert "RUNS OVER TIME" in seen["over_time"] and f"about {over['minutes']} min" in seen["over_time"]
    assert "ask if they're OK" in seen["over_time"] and drops[0] in seen["over_time"]
    assert "session_length" in seen and "over_time" not in {k for k in seen if k == "ops"}

    # A reply that says it fits loses that line and gets the server's.
    preview = AdaptPreviewOut(**{k: v for k, v in out.items() if k in AdaptPreviewOut.model_fields})
    fixed = session_length.ensure_flagged(FITS_REPLY, preview.over_time)
    assert "fits" not in fixed and f"about {over['minutes']} min" in fixed
    assert "OK with that?" in fixed and drops[0].lower() in fixed
    # One that already gives the number is the coach's own words, kept as written.
    own = f"That takes it to about {over['minutes']} min, over your 30. OK with that?"
    assert session_length.ensure_flagged(own, preview.over_time) == own

    # The chips offer the drop first (the card itself carries Apply and Dismiss).
    chips = quick_replies.build(model_labels=["Sounds good"], plan_diff=preview)
    assert [c.label for c in chips] == [f"Drop {drops[0]}", "Sounds good"]
    assert all(c.card and c.action == "send" for c in chips)

    # The number is the workout's own: applied, the session shows the same estimate.
    assert s.apply(plan["id"], out).status_code == 200
    (applied,) = [x for x in s.sessions(s.plan(plan["id"])) if x["id"] == nxt["id"]]
    assert applied["estimated_minutes"] == over["minutes"]


def test_a_change_that_still_fits_is_not_flagged_and_says_its_length(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    _, nxt = _setup(s, minutes=120)
    out = _add(s, nxt, _names(s, "biceps"))
    assert out["applicable"], out
    assert out["over_time"] == []
    (length,) = out["session_length"]
    assert length["window_minutes"] == 120 and length["minutes"] > nxt["estimated_minutes"]
    seen = for_model("propose_plan_change", out)
    assert "over_time" not in seen and f"about {length['minutes']} min" in seen["session_length"][0]
    assert session_length.ensure_flagged(FITS_REPLY, out["over_time"]) == FITS_REPLY


def test_the_window_falls_back_to_what_the_data_says():
    from app.models import UserModel
    from app.models.profile import PlanningInputs

    assert session_length.window_minutes(UserModel(session_minutes=45)) == 45
    assert session_length.window_minutes(UserModel(), PlanningInputs(session_minutes=35)) == 35
    assert session_length.window_minutes(UserModel(), PlanningInputs()) is None


def test_too_long_drop_something_else_keeps_what_the_card_added(scenario):
    """Live eval 0.37.0: after "too long, drop something else" the revised card was
    worked out on the plan without the curls, so it dropped the row *and* lost the curls
    ("now about 20 minutes")."""
    s: Scenario = scenario("upper_body_gym_goer")
    # A window the added curls run over and one drop brings back under, with the lighter
    # sets the first-guess weights get (load.first_guess.v2, warmup.lighter_sets.v1).
    plan, nxt = _setup(s, 45)
    curl = _names(s, "biceps")
    first = _add(s, nxt, curl)
    (over,) = first["over_time"]
    drop = over["drop_options"][0]

    # The coach sees the session as the card has it, curls included.
    seen = s.coach_tool("get_plan", {})
    (shown,) = [x for x in seen["upcoming"]["sessions"] if x["session_id"] == nxt["id"]]
    assert shown.get("pending") and curl in [p["exercise"] for p in shown["prescriptions"]]

    second = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "remove", "prescription_id": drop["prescription_id"]},
    ]})
    assert second["ok"] and second["applicable"], second
    (op,) = second["ops"]
    names = [p["display_name"] for p in op["new_prescriptions"]]
    assert curl in names and drop["exercise"] not in names
    assert second["revised"] and second["over_time"] == []
    (length,) = second["session_length"]
    assert length["minutes"] == drop["minutes_after"] <= 45

    assert s.apply(plan["id"], second).status_code == 200
    (applied,) = [x for x in s.sessions(s.plan(plan["id"])) if x["id"] == nxt["id"]]
    assert [p["display_name"] for p in applied["prescriptions"]] == names
    assert applied["estimated_minutes"] == length["minutes"]


def test_another_workouts_number_doesnt_count_as_saying_it_runs_over():
    """Live 2026-12-02: "the workouts run about 65 minutes" on a card whose Wednesday runs
    72 min passed as flagged. Only the first over-time workout's number or the longest one
    counts; anything else gets the server's line."""
    over = [
        {"day": "Wednesday 2 Dec", "minutes": 72, "window_minutes": 60, "over_by": 12,
         "drop_options": []},
        {"day": "Friday 4 Dec", "minutes": 65, "window_minutes": 60, "over_by": 5,
         "drop_options": []},
        {"day": "Monday 7 Dec", "minutes": 78, "window_minutes": 60, "over_by": 18,
         "drop_options": []},
    ]
    undersold = "More arm work in every session. The workouts run about 65 minutes now."
    fixed = session_length.ensure_flagged(undersold, over)
    assert fixed != undersold and "up to 78 min" in fixed
    for said in ("Wednesday now takes about 72 min.", "Workouts run up to 78 min."):
        assert session_length.ensure_flagged(said, over) == said


def _over(day: str, minutes: int) -> dict:
    label = f"{date.fromisoformat(day):%A} {date.fromisoformat(day).day} Dec"
    return {"session_id": day, "day": label, "date": day, "minutes": minutes,
            "window_minutes": 30, "over_by": minutes - 30,
            "drop_options": [{"exercise": "Marching on the Spot", "saves_minutes": 6,
                              "minutes_after": 29}]}


def test_the_servers_line_names_every_day_that_runs_over_and_the_longest():
    """Live, 2026-12-06: a change to Wednesdays (35 min) and Fridays (37) was told as "your
    Wednesday workout runs about 35 min"; the athlete trimmed Wednesday and the Fridays
    stayed over without a word."""
    from app import i18n

    over = [_over("2026-12-09", 35), _over("2026-12-11", 37), _over("2026-12-16", 35)]
    line = session_length.ensure_flagged("Added glute bridges for your pelvic floor.", over)
    assert "Wednesday and Friday workouts run up to 37 min" in line, line
    # The drop was worked out on one workout: not offered for several days.
    assert "Marching" not in line
    with i18n.use("fr"):
        fr = session_length.flag_line(over)
    assert "tes séances du mercredi et vendredi durent jusqu’à 37 min" in fr, fr
    # One weekday: named in the reader's language, with the drop.
    with i18n.use("fr"):
        one = session_length.flag_line([_over("2026-12-09", 35)])
    assert "ta séance du mercredi dure environ 35 min" in one and "Marching" not in one.split("retirer")[0]
