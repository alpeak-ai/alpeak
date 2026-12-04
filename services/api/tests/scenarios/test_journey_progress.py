"""Journey: "am I getting stronger?" (the Progress screen, `GET /progress`).

What was done, from the sets logged (never from the plan's targets): workouts per week,
each lift's best set and its days for a chart, and the new records, where a record is a
day that beat every earlier day on that lift. The first time a lift is done is not a record.
"""

from __future__ import annotations

from datetime import date, timedelta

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
    monday = date.today() - timedelta(days=date.today().weekday())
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

