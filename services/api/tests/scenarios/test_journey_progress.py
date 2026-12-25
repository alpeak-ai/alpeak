"""Journey: "am I getting stronger?" (the Progress screen, `GET /progress`).

What was done, from the sets logged (never from the plan's targets): workouts per week,
each lift's best set and its days for a chart, and the new records, where a record is a
day that beat every earlier day on that lift. The first time a lift is done is not a record.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from app import clock
from app.coach.progress import progress
from app.models import Observation, ObservationKind

from .harness import Scenario


def test_progress_shows_workouts_each_lifts_best_and_new_records(scenario):
    s: Scenario = scenario("steady_intermediate")
    empty = s.client.get("/progress").json()
    assert empty["workouts"] == 0 and empty["lifts"] == [] and empty["records"] == []
    assert len(empty["weeks"]) == 8 and all(w["workouts"] == 0 for w in empty["weeks"])

    plan = s.build_plan(started_weeks_ago=2)
    past = s.past_sessions(plan)
    assert len(past) >= 4
    for i, session in enumerate(past[:4]):
        s.log_session(plan["id"], session, load=1.0 + 0.1 * i)

    out = s.client.get("/progress").json()
    assert out["workouts"] == len({x["date"] for x in past[:4]})
    assert sum(w["workouts"] for w in out["weeks"]) == out["workouts"]
    monday = clock.today() - timedelta(days=clock.today().weekday())
    assert out["weeks"][-1]["start"] == monday.isoformat()

    lifts = {x["exercise"]: x for x in out["lifts"]}
    assert lifts
    repeated = [x for x in lifts.values() if x["sessions"] > 1 and x["weighted"]]
    assert repeated, "some lift comes back in the plan"
    for lift in repeated:
        # Heavier each time: the best is the latest, and it beat the first.
        assert lift["best"] == lift["latest"]
        assert lift["latest"]["weight_kg"] > lift["first"]["weight_kg"]
        assert [p["date"] for p in lift["points"]] == sorted(p["date"] for p in lift["points"])
    # Every repeat that went up is a record; a lift done once has nothing to beat.
    record_lifts = {r["exercise"] for r in out["records"]}
    assert record_lifts == {x["exercise"] for x in repeated}
    assert out["records"] == sorted(out["records"], key=lambda r: r["date"], reverse=True)


def test_timed_work_is_counted_in_seconds():
    """A plank or a bike has no reps: its best is the longest one, and a longer one is a
    record. Seconds a watch puts on a set with reps are left out."""
    today = clock.today()

    def did(days_ago: int, name: str, **payload) -> Observation:
        day = today - timedelta(days=days_ago)
        return Observation(user_id="u1", source="manual", external_id=f"{name}{days_ago}",
                           kind=ObservationKind.activity, day=day,
                           timestamp=datetime(day.year, day.month, day.day, 12, tzinfo=UTC),
                           payload={"type": "set", "exercise_name": name, **payload})

    out = progress([did(9, "Plank", duration_seconds=30), did(2, "Plank", duration_seconds=45),
                    did(2, "Push-Up", reps=10, duration_seconds=33)], as_of=today)
    lifts = {x["exercise"]: x for x in out["lifts"]}
    assert (lifts["Plank"]["first"]["seconds"], lifts["Plank"]["best"]["seconds"]) == (30, 45)
    assert [(r["exercise"], r["seconds"]) for r in out["records"]] == [("Plank", 45)]
    assert lifts["Push-Up"]["best"]["reps"] == 10 and lifts["Push-Up"]["best"]["seconds"] is None


def test_the_workout_summary_names_new_bests_before_saving(scenario):
    """"Did I beat anything today?": the live workout's summary asks which of its sets beat
    that lift's best of every earlier day, by the same rule as the Progress screen."""
    s: Scenario = scenario("steady_intermediate")
    plan = s.build_plan(started_weeks_ago=2)
    past = s.past_sessions(plan)
    s.log_session(plan["id"], past[0])
    done = {p["display_name"] for p in past[0]["prescriptions"]}
    later = next(x for x in s.sessions(plan)[len(past):]
                 if done & {p["display_name"] for p in x["prescriptions"]})
    fresh = s.plan(plan["id"])
    first = next(x for x in s.sessions(fresh) if x["id"] == past[0]["id"])
    logged = {p["display_name"]: p["actuals"][-1] for p in first["prescriptions"] if p["actuals"]}

    entries, heavier, same, new = [], [], [], []
    for p in later["prescriptions"]:
        before = logged.get(p["display_name"])
        if before is None:
            new.append(p["id"])
            entries.append({"prescription_id": p["id"], "sets": 3, "reps": 8, "weight_kg": 20.0})
        elif before.get("weight_kg") and not heavier:
            heavier.append(p["id"])
            entries.append({"prescription_id": p["id"], "sets": 3, "reps": before["reps"],
                            "weight_kg": before["weight_kg"] + 5})
        else:
            same.append(p["id"])
            entries.append({"prescription_id": p["id"], "sets": 3, "reps": before["reps"],
                            "weight_kg": before.get("weight_kg")})
    assert heavier, "a lift from the first workout comes back"

    r = s.client.post(f"/plans/{plan['id']}/sessions/{later['id']}/bests", json={"entries": entries})
    assert r.status_code == 200, r.text
    assert r.json()["bests"] == heavier  # not the repeats, not a lift done for the first time
    # A lift done for the first time is today's starting line instead.
    assert r.json()["firsts"] == new
    # The first workout two weeks after the first one: the line on the first month.
    assert r.json()["milestone"].startswith("Two weeks in.")

    # Read-only: nothing was logged.
    assert s.client.get("/progress").json()["workouts"] == 1
    # Someone else's plan is not found.
    assert s.client.post(f"/plans/nope/sessions/{later['id']}/bests",
                         json={"entries": []}).status_code == 404


def test_a_first_workout_is_all_starting_line(scenario):
    """The first workout has nothing to beat: every lift in it is the number to beat next
    time, and none is a "new best"."""
    s: Scenario = scenario("steady_intermediate")
    plan = s.build_plan(started_weeks_ago=0)
    first = s.sessions(plan)[0]
    entries = [{"prescription_id": p["id"], "sets": 3, "reps": 8, "weight_kg": 20.0}
               for p in first["prescriptions"]]
    r = s.client.post(f"/plans/{plan['id']}/sessions/{first['id']}/bests", json={"entries": entries})
    assert r.status_code == 200, r.text
    assert r.json()["bests"] == []
    assert r.json()["firsts"] == [p["id"] for p in first["prescriptions"]]


def test_weeks_in_a_row_counts_up_to_this_week_without_breaking_before_sunday():
    """"5 weeks in a row" on Progress: Monday weeks with a workout, up to this one."""
    from datetime import date, timedelta

    from app.coach.progress import weeks_in_a_row

    wed = date(2026, 12, 2)  # a Wednesday
    mondays = [wed - timedelta(days=2, weeks=k) for k in range(1, 4)]  # last 3 weeks
    assert weeks_in_a_row(set(mondays), wed) == 3  # not trained yet this week: still 3
    assert weeks_in_a_row({*mondays, wed}, wed) == 4
    gap = {mondays[0], mondays[2]}  # a week off in between
    assert weeks_in_a_row(gap, wed) == 1
    assert weeks_in_a_row(set(), wed) == 0


def test_a_workout_done_from_a_synced_watch_workout_counts_on_progress(scenario):
    """A plan workout marked done by a synced watch or phone workout (no named sets came
    in with it) counts on Progress, as it does on Today's week: one count of the week's
    workouts on both screens."""
    from app.coach import plan_service
    from app.models import SessionStatus

    s: Scenario = scenario("steady_intermediate")
    plan = s.build_plan(started_weeks_ago=2)
    past = s.past_sessions(plan)
    synced, skipped = past[0], past[1]

    def _mut(p) -> None:
        for x in p.all_sessions():
            if x.id == synced["id"]:
                x.status, x.activity_id = SessionStatus.done, "garmin-123"
            elif x.id == skipped["id"]:
                x.status = SessionStatus.skipped

    plan_service.update_plan(s.container.repo, plan["id"], _mut)
    out = s.client.get("/progress").json()
    day = date.fromisoformat(synced["date"])
    monday = (day - timedelta(days=day.weekday())).isoformat()
    week = next(w for w in out["weeks"] if w["start"] == monday)
    # The synced workout counts; the skipped one doesn't.
    assert week["workouts"] == 1
    assert out["workouts"] == 1
