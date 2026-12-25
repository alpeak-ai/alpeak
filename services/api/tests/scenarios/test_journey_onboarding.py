"""Journey — "I open the app and set up my training by tapping" (DESIGN.md §7 cold start).

Onboarding asks one question per message, each with tap answers that belong to that
question only (app/coach/onboarding.py). A tap is applied in code with no model call, so
the whole flow, down to the plan, works with no model key; typed text still needs the
model (its live checks are in tests/integration/test_llm_live.py). When every answer is
in, the coach sends a recap card whose items reopen their question and whose "Build my
plan" builds the plan.

Invariants pinned here:
- every coach reply asks exactly one question (or is the recap / plan-ready message);
- tapping through needs no model: nothing is metered, keyless;
- injuries count as answered only by an explicit answer, never by other answers;
- connected data never answers a step silently (its one confirm message is pinned in
  test_journey_welcome.py);
- what the athlete reads carries no app internals or jargon.
"""

from __future__ import annotations

import re
from datetime import date

import pytest

from app.models import SINGLE_USER_ID

from .harness import Scenario

# Words that must never reach the athlete during onboarding (app internals, jargon).
INTERNAL = re.compile(
    r"\b(api key|server|trait|profile|llm|model|session|block|deload|calendar tab|rir)\b",
    re.IGNORECASE,
)

TAPS: list[tuple[str, tuple[str, ...]]] = [
    ("goal", ("lose_fat",)),
    ("experience", ("returning",)),
    ("activity", ("light",)),
    ("age", ("30_44",)),
    ("sex", ("unsaid",)),
    ("body", ("skip",)),
    ("days_per_week", ("3",)),
    ("training_days", ("tuesday", "thursday", "saturday")),
    ("session_minutes", ("45",)),
    ("equipment", ("full_gym",)),
    ("injuries", ("none",)),
]


def _athlete_text(body: dict) -> str:
    parts = [body.get("reply", "")]
    q = body.get("question")
    if q:
        parts += [q["text"], *(c["label"] for c in q["choices"])]
    r = body.get("recap")
    if r:
        parts += [r["title"], r["plan"], r["why"], r["note"], r["build_label"]]
        parts += [f'{i["label"]} {i["value"]}' for i in r["items"]]
    parts += [c["label"] for c in body.get("quick_replies") or []]
    return "\n".join(parts)


def _assert_plain(body: dict) -> None:
    text = _athlete_text(body)
    hit = INTERNAL.search(text)
    assert hit is None, f"internal word {hit.group(0)!r} in what the athlete reads:\n{text}"


def test_cold_start_by_taps_only_builds_on_the_last_answer_with_no_model(scenario):
    s: Scenario = scenario("steady_intermediate")
    first = s.onboarding()
    assert first["question"]["step"] == "goal"
    assert first["question"]["text"] == "What do you want from training right now?"
    assert [c["label"] for c in first["question"]["choices"]] == [
        "Build muscle", "Get stronger", "Lose weight", "Get fit and healthy", "Something else",
    ]

    for i, (step, values) in enumerate(TAPS):
        assert s.onboarding()["question"]["step"] == step, "questions come in order"
        # The last answer builds the plan; held here to read what it will be first.
        body = s.tap(step, *values, hold=i + 1 == len(TAPS))
        _assert_plain(body)
        if i + 1 < len(TAPS):
            q = body["question"]
            assert q is not None and body["recap"] is None
            assert q["step"] == TAPS[i + 1][0]
            # One question per message: the reply ends with it, and asks nothing else.
            assert body["reply"].endswith(q["text"])
            assert body["reply"].count("?") == 1
        assert body["quick_replies"] == []  # the question's own chips, nothing mixed in

    recap = body["recap"]
    assert recap is not None and body["question"] is None
    items = {i["step"]: i["value"] for i in recap["items"]}
    assert items["goal"] == "Lose weight"
    assert items["days_per_week"] == "3 a week (Tue, Thu and Sat)"
    assert items["session_minutes"] == "45 min"
    assert items["equipment"] == "Full gym"
    assert items["injuries"] == "Nothing to note"
    assert recap["plan"] == "5 weeks, whole-body workouts, the last week lighter"  # ramp-up week on top
    # Goal-aware (goal_copy): a fat-loss athlete is told why it suits fat loss, never
    # that it is built for growth.
    assert "fat" in recap["why"].lower()
    assert not re.search(r"growth|building muscle|built for (muscle|strength)", recap["why"], re.IGNORECASE)
    assert recap["note"] == "You can change any of this later."
    assert recap["build_label"] == "Build my plan"

    # Without `hold`, the last answer builds at once: no recap to confirm.
    built = s.tap(*TAPS[-1][:1], *TAPS[-1][1])
    _assert_plain(built)
    assert built["created_plan"] is True and built["plan_id"]
    assert built["recap"] is None
    assert "calendar" not in built["reply"].lower()
    assert "garmin" not in built["reply"].lower(), "the plan message names no provider"
    # Sync is offered only when an app is connected (CI: nothing is; a laptop with Garmin
    # tokens on disk: it is).
    connected = s.garmin_connected()
    assert [q["label"] for q in built["quick_replies"]] == (
        ["See my first workout", "Sync", "More variety", "Exercises I like"] if connected
        else ["See my first workout", "More variety", "Exercises I like"])
    # The message ends by inviting changes to their taste, once.
    assert built["reply"].endswith("Tell me what you like and I'll rework it.")
    assert ("Sync" in built["reply"]) is connected

    plan = s.plan(built["plan_id"])
    weekdays = {date.fromisoformat(x["date"]).weekday()
                for b in plan["blocks"] for w in b["weeks"] for x in w["sessions"]}
    assert weekdays == {1, 3, 5}, "the plan is on the days the athlete picked"

    # Tapping through cost nothing: no model call was made.
    usage = s.client.get("/usage").json()
    assert usage["event_count"] == 0
    # The transcript reads as a conversation, first question included.
    msgs = s.coach_messages()
    assert msgs[0]["role"] == "assistant" and msgs[0]["content"].endswith(
        "What do you want from training right now?")
    assert msgs[1] == {**msgs[1], "role": "user", "content": "Lose weight"}
    assert s.onboarding() == {"question": None, "recap": None, "has_plan": True,
                              "answered": 11, "total": 11, "welcome": False,
                              "tour": True, "form": []}  # a new plan: show the athlete around


def test_typed_text_with_no_key_says_offline_and_taps_still_build(scenario):
    s: Scenario = scenario("steady_intermediate")
    r = s.client.post("/chat", json={"message": "I want to get fitter"})
    assert r.status_code == 503
    assert r.json()["detail"]["message"] == "The coach is offline right now. Tap an answer instead."
    for step, values in TAPS:
        body = s.tap(step, *values)
    assert body["created_plan"] is True  # the last answer builds it


def test_injuries_are_answered_only_by_an_explicit_answer(scenario):
    s: Scenario = scenario("steady_intermediate")
    # "none" is an answer to the equipment question; it says nothing about injuries.
    for step, values in TAPS[:-1]:
        s.tap(step, *(("none",) if step == "equipment" else values))
    state = s.onboarding()
    assert state["question"]["step"] == "injuries"
    assert state["recap"] is None
    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    assert user.constraints_asked is False
    # "Yes, let me explain" opens the keyboard: it answers nothing by itself.
    body = s.tap("injuries", "explain")
    assert body["question"]["step"] == "injuries"
    r = s.client.post("/chat", json={"message": "", "onboarding": {"kind": "build"}})
    assert r.json()["created_plan"] is False, "no plan before injuries are answered"
    assert s.tap("injuries", "none")["created_plan"] is True


def test_recap_item_reopens_only_that_question(scenario):
    s: Scenario = scenario("steady_intermediate")
    for step, values in TAPS:
        s.tap(step, *values, hold=True)
    body = s.tap("session_minutes", kind="ask")
    assert body["question"]["step"] == "session_minutes"
    assert body["recap"] is None
    body = s.tap("session_minutes", "60", hold=True)
    assert body["recap"] is not None, "only that question was asked again"
    items = {i["step"]: i["value"] for i in body["recap"]["items"]}
    assert items["session_minutes"] == "60 min"

    # A new number of days no longer matches the picked days: they are asked next.
    s.tap("days_per_week", kind="ask")
    body = s.tap("days_per_week", "4", hold=True)
    assert body["question"]["step"] == "training_days"
    body = s.tap("training_days", "monday", "tuesday", "thursday", "friday", hold=True)
    items = {i["step"]: i["value"] for i in body["recap"]["items"]}
    assert items["days_per_week"] == "4 a week (Mon, Tue, Thu and Fri)"
    assert body["recap"]["plan"] == "5 weeks, upper-body and lower-body workouts, the last week lighter"


def test_training_days_preselect_a_spread_and_any_days_works(scenario):
    s: Scenario = scenario("steady_intermediate")
    for step, values in TAPS[:7]:
        body = s.tap(step, *values, hold=True)
    q = body["question"]
    assert q["step"] == "training_days" and q["multi"] is True
    assert q["preselected"] == ["monday", "wednesday", "friday"]
    assert [c["label"] for c in q["choices"]] == [
        "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun", "Any days",
    ]
    body = s.tap("training_days", "any", hold=True)
    assert body["question"]["step"] == "session_minutes"
    for step, values in TAPS[8:]:
        body = s.tap(step, *values, hold=True)
    items = {i["step"]: i["value"] for i in body["recap"]["items"]}
    assert items["days_per_week"] == "3 a week, any days"


def test_choices_handled_by_the_app_answer_nothing(scenario):
    s: Scenario = scenario("steady_intermediate")
    q = s.onboarding()["question"]
    other = next(c for c in q["choices"] if c["value"] == "other")
    assert other["keyboard"] is True  # "Something else" opens the keyboard
    assert other["prompt"]  # with a hint in the box, so the tap visibly does something
    body = s.tap("goal", "other")
    assert body["question"]["step"] == "goal"
    for step, values in TAPS[:9]:
        s.tap(step, *values)
    q = s.onboarding()["question"]
    pick = next(c for c in q["choices"] if c["value"] == "pick")
    assert pick["opens"] == "equipment"  # "Let me pick" opens the Equipment screen in Profile
    assert s.tap("equipment", "pick")["question"]["step"] == "equipment"


def test_typing_exactly_an_answer_is_the_same_as_tapping_it(scenario):
    """A bare "3" typed at the days question is that tap: no model (the model was seen to
    acknowledge it and fill nothing, so the question came again)."""
    s: Scenario = scenario("steady_intermediate")
    for step, values in TAPS[:6]:
        s.tap(step, *values)
    r = s.client.post("/chat", json={"message": "3"})
    assert r.status_code == 200, r.text  # keyless: no model needed
    assert r.json()["question"]["step"] == "training_days"
    assert s.container.repo.get_user_model(SINGLE_USER_ID).days_per_week == 3
    s.tap("training_days", "monday", "wednesday", "friday")
    r = s.client.post("/chat", json={"message": "45 min."})
    assert r.status_code == 200 and r.json()["question"]["step"] == "equipment"
    # Anything more than an answer still needs the coach (keyless here: offline).
    assert s.client.post("/chat", json={"message": "full gym but no squat rack"}).status_code == 503
    assert s.client.get("/usage").json()["event_count"] == 0


def test_height_and_weight_are_optional_and_read_from_what_was_typed(scenario):
    """Asked with a reason and a skip (product decision, 2026-11-28); typed with units, they are read
    in code, so no model is needed."""
    s: Scenario = scenario("steady_intermediate")
    for step, values in TAPS[:5]:
        s.tap(step, *values, hold=True)
    q = s.onboarding()["question"]
    assert q["step"] == "body"
    assert [c["label"] for c in q["choices"]] == ["Add them", "Skip"]
    # "Add them" opens height and weight fields (a tap that only focused the message box
    # looked dead, seen in prod 2026-11-29); "add" by itself answers nothing.
    add = q["choices"][0]
    assert (add["opens"], add["keyboard"]) == ("body", False)
    assert s.tap("body", "add", hold=True)["question"]["step"] == "body"
    r = s.client.post("/chat", json={"message": "I'm 1m65 and weigh about 135 kg"})
    assert r.status_code == 200, r.text
    assert r.json()["question"]["step"] == "days_per_week"
    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    assert (user.height_cm, user.body_mass_kg) == (165.0, 135.0)
    for step, values in TAPS[6:]:
        body = s.tap(step, *values, hold=True)
    items = {i["step"]: i["value"] for i in body["recap"]["items"]}
    assert items["body"] == "165 cm, 135 kg"
    assert items["activity"] == "Some walking"
    assert s.client.get("/usage").json()["event_count"] == 0


def test_height_and_weight_fields_answer_the_question_in_either_unit(scenario):
    """What the "Add them" fields send back: metric or imperial, either value alone."""
    s: Scenario = scenario("steady_intermediate")
    for step, values in TAPS[:5]:
        s.tap(step, *values)
    assert s.tap("body", "5 ft 10 in, 180 lb")["question"]["step"] == "days_per_week"
    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    assert (user.height_cm, user.body_mass_kg) == (178.0, 81.6)
    s.tap("body", kind="ask")
    assert s.tap("body", "172.5 cm")["question"]["step"] == "days_per_week"
    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    assert (user.height_cm, user.body_mass_kg) == (172.0, 81.6)
    assert s.client.get("/usage").json()["event_count"] == 0


def test_fewer_days_than_a_week_asks_for_the_rest(scenario):
    """Coach eval plan_fit_build_muscle_30 (2026-12-03): 3 days a week, then "Tue" alone,
    and the recap read "3 a week (Tue)". The days still to pick are asked for, with the
    ones they gave kept."""
    s = scenario("new_to_training_muscle")
    s.onboarding()
    for step, values in [("goal", ("build_muscle",)), ("experience", ("new",)),
                         ("activity", ("inactive",)), ("age", ("18_29",)),
                         ("sex", ("male",)), ("body", ("skip",)), ("days_per_week", ("3",))]:
        q = s.onboarding().get("question")
        if q and q["step"] == step:
            ok = {c["value"] for c in q["choices"]}
            s.tap(step, *(tuple(v for v in values if v in ok) or (min(ok),)))
    body = s.tap("training_days", "tuesday")
    assert "Which 2 other days?" in body["reply"], body["reply"]
    q = s.onboarding()["question"]
    assert q["step"] == "training_days" and "tuesday" in q["preselected"]
    assert len(q["preselected"]) == 3
    s.tap("training_days", "tuesday", "thursday", "saturday")
    assert s.onboarding()["question"]["step"] != "training_days"


def test_the_recap_says_new_to_strength_training_for_not_yet(scenario):
    s = scenario("new_to_training_muscle")
    s.onboarding()
    s.tap("goal", "build_muscle")
    s.tap("experience", "new")
    body = s.tap("experience", kind="ask")
    assert body is not None
    from app.coach import onboarding
    from app.models import SINGLE_USER_ID

    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    r = onboarding.recap(user, onboarding.known_inputs(s.container.repo, SINGLE_USER_ID))
    exp = next(i for i in r.items if i.step == "experience")
    assert exp.value == "New to strength training"


@pytest.mark.parametrize("sent", ["get_fitter", "feel_healthier", "get_back"])
@pytest.mark.parametrize(("age", "kind"), [("30_44", None), ("60_69", "health")])
def test_one_goal_for_fitter_healthier_and_back_in_shape(scenario, sent, age, kind):
    """They gave the same programme, so setup offers one goal (product decision, 2026-12-25).
    An older app can still send the two it had; from 60 it is planned as staying strong for
    everyday life, whichever of the goal and the age is answered last."""
    from app.coach import onboarding
    from app.models import SINGLE_USER_ID

    s = scenario("new_to_training_muscle")
    s.onboarding()
    repo = s.container.repo
    for first, then in ((("goal", sent), ("age", age)), (("age", age), ("goal", sent))):
        s.tap(*first)
        s.tap(*then)
        user = repo.get_user_model(SINGLE_USER_ID)
        inputs = onboarding.known_inputs(repo, SINGLE_USER_ID)
        assert onboarding.goal_label(user) == "Get fit and healthy"
        assert onboarding._current(user, inputs, "goal") == ["get_fitter"]
        assert (user.goal_kind and user.goal_kind.value) == kind
    # A profile set up with the old goal reads as the new one.
    user.goals = ["feel healthier and stay independent"]
    assert onboarding._current(user, inputs, "goal") == ["get_fitter"]
