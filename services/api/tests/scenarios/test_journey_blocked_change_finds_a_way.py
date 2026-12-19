"""Journey — "move today's workout to tomorrow" gets a solution, never an error.

An athlete, in French: "Decale la seance d'aujourd'hui a demain". Tomorrow would
train the same muscles as the workout the day after, two days in a row, so the plan checks
refused the change, and the athlete got the checks' own English words and ISO dates, in
the reply ("would introduce a safety/coherence issue (chest is trained on back-to-back
days (2026-12-01 and 2026-12-02); allow ~48h recovery…") and in red on the change card.

"I come with a problem, it should answer with a solution." Now (app/coach/plan_fix.py):
1. the card keeps the day asked for and also moves the next workouts so no muscle works
   two days in a row, and the reply says so in one plain sentence, in French;
2. when the next workout can't move, the workout goes to the nearest day that works;
3. nothing the athlete sees carries the checks' words, numbers or ISO dates: not the reply,
   not the card, not the error an Apply that no longer fits gets back.

What the model then writes is LLM behaviour (coach evals `move_today_blocked_fr`,
`move_today_blocked`); what the tools and the server's words do is pinned here.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from app import clock, i18n
from app.coach import reply_guard, safety
from app.coach.orchestrator import _schedule_reply
from app.models import SINGLE_USER_ID, Plan

from .harness import Scenario, today_then_day_after

ASKED = "Decale la seance d'aujourd'hui a demain"
ISO = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
#: The checks' English, as it reached the athlete.
CHECK_WORDS = ("safety/coherence", "back-to-back", "48h", "Bloqué", "Blocked", "Move ")


def _plan(s: Scenario, plan_id: str) -> Plan:
    return Plan.model_validate(s.plan(plan_id))


def _move_tomorrow(s: Scenario, session_id: str, *, locale: str = "fr") -> dict:
    with i18n.use(locale):
        return s.coach_tool("propose_plan_change", {"ops": [
            {"action": "move", "session_id": session_id, "day": "tomorrow"}]},
            message=ASKED, athlete_words=ASKED)


def _athlete_sees(out: dict, locale: str = "fr") -> str:
    """Everything of the turn the athlete reads: the server-written reply and the card."""
    with i18n.use(locale):
        reply = _schedule_reply(out, [])
    card = " ".join(str(op.get("rationale") or "") for op in out["ops"])
    return f"{reply}\n{card}\n{out.get('adjusted', '')}\n{out.get('blocked_why', '')}"


def test_the_move_keeps_tomorrow_and_moves_the_next_workouts(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan_id, today_id, after_id = today_then_day_after(s)
    today = clock.today()
    tomorrow = today + timedelta(days=1)

    # As asked, the move fails the checks: the same muscles two days in a row.
    plan = _plan(s, plan_id)
    from app.coach import adaptation
    from app.models.diff import DiffOp, DiffOpType, PlanDiff

    asked = PlanDiff(ops=[DiffOp(op=DiffOpType.move_session, session_id=today_id,
                                 new_date=tomorrow)])
    refused = adaptation.validate_and_apply(plan, asked, s.container.catalog)
    assert not refused.applied
    assert {i.kind for i in refused.new_issues} == {"recovery"}

    out = _move_tomorrow(s, today_id)
    assert out["ok"] and out["applicable"], out
    assert out["refused_as_asked"], "the coach still reads what the checks refused"
    moves = {op["session_id"]: date.fromisoformat(op["new_date"]) for op in out["ops"]
             if op["op"] == "move_session"}
    assert moves[today_id] == tomorrow, "the day asked for is kept"
    assert after_id in moves and moves[after_id] > tomorrow + timedelta(days=1)
    assert len(moves) <= 3

    # Said in French, plainly: what else moves, and why, in one sentence.
    assert out["adjusted"].startswith("La décaler seule au ")
    assert "reviendrait à travailler les mêmes muscles deux jours de suite" in out["adjusted"]
    assert "j’ai donc aussi décalé la séance du " in out["adjusted"]
    seen = _athlete_sees(out)
    assert seen.startswith(out["adjusted"])
    assert "Appliquer" not in seen  # saved with the reply: nothing to tap
    assert all(op["rationale"].startswith("Déplacer la séance ") for op in out["ops"])
    assert not ISO.search(seen) and not any(w in seen for w in CHECK_WORDS), seen
    assert not reply_guard.quotes_checks(seen)

    # Apply: the plan has the change, and no muscle two days in a row that wasn't before.
    before = set(safety.validate_plan(plan, s.container.catalog))
    r = s.apply(plan_id, out)
    assert r.status_code == 200, r.text
    after = _plan(s, plan_id)
    by_id = {x.id: x for x in after.all_sessions()}
    assert by_id[today_id].date == tomorrow
    assert not [i for i in safety.validate_plan(after, s.container.catalog) if i not in before]
    assert not any(x.date == today for x in after.all_sessions()), "today stays free"


def test_the_same_move_in_english(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    _, today_id, _ = today_then_day_after(s)
    out = _move_tomorrow(s, today_id, locale="en")
    assert out["applicable"]
    assert out["adjusted"].startswith("Moving it to ")
    # The muscles are named when there are only a few ("(abs and lats)").
    assert re.search(r"alone would mean training the same muscles two days in a row"
                     r"( \([^)]+\))?, so I've also moved the ", out["adjusted"]), out["adjusted"]
    seen = _athlete_sees(out, "en")
    assert not ISO.search(seen) and "back-to-back" not in seen and "48h" not in seen


def _done_ahead(s: Scenario, plan_id: str, after_id: str, *, skip_next: bool) -> None:
    """The workout the day after is done already (logged ahead), so it can't move; with
    `skip_next` the workout after it is skipped, which frees its day."""
    from app.coach import plan_service
    from app.models import SessionStatus

    def _mut(p) -> None:
        later = sorted((x for x in p.all_sessions() if x.date > clock.today()), key=lambda x: x.date)
        after = next(x for x in later if x.id == after_id)
        after.status = SessionStatus.done
        if skip_next:
            nxt = next(x for x in later if x.date > after.date)
            nxt.status = SessionStatus.skipped

    plan_service.update_plan(s.container.repo, plan_id, _mut)


def test_when_the_next_workout_cant_move_it_goes_to_a_day_that_works(scenario):
    """Tomorrow can't work and the next workout can't make room: the nearest day that
    works is offered instead, never today again, said plainly."""
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan_id, today_id, after_id = today_then_day_after(s)
    _done_ahead(s, plan_id, after_id, skip_next=True)
    out = _move_tomorrow(s, today_id)
    assert out["applicable"], (out.get("new_issues"), out.get("dropped"), out["ops"])
    (move,) = [op for op in out["ops"] if op["op"] == "move_session"]
    landed = date.fromisoformat(move["new_date"])
    # Not today, not tomorrow, and not the day after the done workout (two days in a row).
    assert landed - clock.today() >= timedelta(days=4)
    assert out["adjusted"].startswith("La décaler au ")
    assert "je l’ai donc mise au " in out["adjusted"]
    assert not ISO.search(_athlete_sees(out))


def test_when_nothing_works_the_athlete_gets_plain_words_and_a_way_forward(scenario):
    """No day this week works without moving three workouts: no card the athlete would
    see, the coach is told to find another way (skip it, another week), and the server's
    words are plain French with a way forward."""
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan_id, today_id, after_id = today_then_day_after(s)
    _done_ahead(s, plan_id, after_id, skip_next=False)
    out = _move_tomorrow(s, today_id)
    if out["applicable"]:  # a week laid out with more room (date-dependent): fine too
        assert out["adjusted"] and not ISO.search(_athlete_sees(out))
        return
    # The muscles are named when there are few of them (plan_fix.MAX_NAMED).
    assert re.fullmatch(r"Je ne peux pas faire ce changement tel quel\u00a0: cela reviendrait à "
                        r"travailler les mêmes muscles deux jours de suite( \([^)]+\))?\.",
                        out["blocked_why"]), out["blocked_why"]
    assert "athlete will NOT see this card" in out["note"]
    seen = _athlete_sees(out)
    assert "Dis-moi quel jour t’arrange, ou s’il faut la sauter" in seen
    with i18n.use("fr"):
        reply = _schedule_reply(out, [])
    assert not ISO.search(reply) and not any(w in reply for w in CHECK_WORDS), reply


def test_an_apply_that_no_longer_fits_says_why_in_plain_french(scenario):
    """A card applied after the plan moved on can fail the checks at apply time: the
    error the web shows is plain words in the athlete's language."""
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan_id, today_id, _ = today_then_day_after(s)
    plan = s.plan(plan_id)
    tomorrow = (clock.today() + timedelta(days=1)).isoformat()
    r = s.client.post(f"/plans/{plan_id}/adapt/apply", headers={"Accept-Language": "fr"}, json={
        "loop": "short", "scope": "session", "rationale": "",
        "ops": [{"op": "move_session", "session_id": today_id, "new_date": tomorrow}],
        "expected_version": plan["version"],
    })
    assert r.status_code == 422
    message = r.json()["detail"]["message"]
    assert re.fullmatch(r"Je ne peux pas faire ce changement tel quel : cela reviendrait à "
                        r"travailler les mêmes muscles deux jours de suite( \([^)]+\))?\.",
                        message), message


def test_the_checks_reasons_in_plain_words():
    """Every kind of issue the checks raise reads as what the change "would mean", in
    the reader's language, with no numbers, limits or dates."""
    from app.coach import plan_fix

    d = date(2026, 12, 1)
    issues = [
        safety.Issue("chest is trained on back-to-back days (…)", "recovery", muscle="chest",
                     days=(d, d + timedelta(days=1))),
        safety.Issue("lats is trained on back-to-back days (…)", "recovery", muscle="lats"),
        safety.Issue("Week 2: biceps has 26 hard sets (> 24/wk ceiling).", "weekly",
                     muscle="biceps"),
        safety.Issue("abdominals jumps 9→15 sets …", "jump", muscle="abdominals"),
        safety.Issue("Bench Press: 12 sets in one session is excessive (> 10).",
                     "session_sets", exercise="barbell_bench_press", name="Bench Press"),
        safety.Issue("Session 2026-12-01 has no exercises.", "empty", days=(d,)),
    ]
    en = plan_fix.reasons(issues)
    assert en == [
        "training the same muscles two days in a row (chest and lats)",
        "more work in one week for your biceps than they can recover from",
        "adding work for your abs faster than is safe from one week to the next",
        "too many sets of Bench Press in one workout",
        "leaving a workout with no exercises",
    ]
    with i18n.use("fr"):
        fr = plan_fix.reasons(issues)
        assert fr[0] == "travailler les mêmes muscles deux jours de suite (pectoraux et dorsaux)"
        assert plan_fix.blocked_words(issues[:1]).startswith(
            "Je ne peux pas faire ce changement tel quel : cela reviendrait à travailler ")
    for text in [*en, *fr]:
        assert not re.search(r"\d", text), text
    # Plain strings (a tool's own notes) say nothing the athlete can picture: the general line.
    assert plan_fix.why(["something internal"]) == "asking more of your body than is safe this week"


def test_what_a_change_left_out_never_reaches_a_french_athlete_in_english():
    """The tool's "Not changed" reasons are English for the coach. A French athlete reads
    only the ones with a French sentence; none with an ISO date, in any language."""
    reasons = [
        "Barbell Bench Press is already in that session",
        "Lat Pulldown: 15 sets is out of range, used 10",
        "swap: no suitable substitute for Barbell Back Squat",
        ("set_exercises: 'Zorblax Wiggle' isn't in the exercise catalog; closest: Wide-Grip "
         "Lat Pulldown (find_exercises lists real names)"),
        ("move: 2026-12-20 is after the current block ends; that needs a new block, not an "
         "extra session"),
        "some brand-new reason the code adds later",
    ]
    en = reply_guard.athlete_reasons(reasons)
    assert not any(ISO.search(r) for r in en)
    assert "some brand-new reason the code adds later" in en
    with i18n.use("fr"):
        fr = reply_guard.athlete_reasons(reasons)
    assert fr == [
        "Barbell Bench Press est déjà dans cette séance",
        "Lat Pulldown : 15 séries, c’est trop ; j’en ai mis 10",
        "rien ne convient à la place de Barbell Back Squat",
        "Zorblax Wiggle ne fait pas partie des exercices que je connais",
    ]


def test_after_apply_the_coach_knows_the_change_is_in_the_plan(scenario):
    """An athlete tapped Apply, then the "Pick another day" chip,
    and the coach answered "I'll keep today's workout where it is": it had no idea the
    card was applied. Now the next turn's context says so, and the card's chips (never its
    own Apply / Dismiss again) are marked to go once the card is applied."""
    from app.coach import pending_proposal, quick_replies
    from app.coach.schemas import AdaptPreviewOut
    from app.models.user import SINGLE_USER_ID

    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan_id, today_id, _ = today_then_day_after(s)
    out = _move_tomorrow(s, today_id, locale="en")
    card = AdaptPreviewOut(**{k: v for k, v in out.items() if k in AdaptPreviewOut.model_fields})
    chips = quick_replies.build(model_labels=["Apply it", "Keep the plan", "Not Saturday"],
                                plan_diff=card)
    assert [(c.label, c.action, c.card) for c in chips] == [("Not Saturday", "send", True)]

    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    before = pending_proposal.context_note(user, _plan(s, plan_id))
    assert before is None or "saved in the plan" not in before
    assert s.apply(plan_id, out).status_code == 200
    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    note = pending_proposal.context_note(user, _plan(s, plan_id))
    assert note is not None and note.startswith("Your last change is saved in the plan")
    assert "Move full body from Monday 30 Nov to Tuesday 1 Dec" in note or "Move full body from" in note
    assert pending_proposal.extra_sessions(user, _plan(s, plan_id)) == []


def test_a_change_never_saved_is_forgotten_by_the_next_turn(scenario):
    """A change is saved with the reply of the turn that made it (no Apply step since
    2026-12-05). One still pending when the next turn starts was never saved (that turn
    failed): the coach doesn't read it as on screen, and it is forgotten."""
    from app.coach import pending_proposal
    from app.models.user import SINGLE_USER_ID

    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan_id, today_id, _ = today_then_day_after(s)
    _move_tomorrow(s, today_id, locale="en")
    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    assert user.pending_proposal is not None
    assert pending_proposal.context_note(user, _plan(s, plan_id)) is None
    assert user.pending_proposal is None


def test_the_athlete_keeps_the_day_asked_for_anyway(scenario):
    """Told tomorrow doesn't fit and offered another day, the athlete still wants tomorrow
    ("garde demain quand même"): the move goes on their day, the save accepts exactly
    what they were warned about, and nothing they read quotes the checks."""
    from app.coach import change_commit
    from app.coach.schemas import AdaptPreviewOut

    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan_id, today_id, after_id = today_then_day_after(s)
    _done_ahead(s, plan_id, after_id, skip_next=True)
    tomorrow = clock.today() + timedelta(days=1)
    insist = "Non, garde demain quand même"
    with i18n.use("fr"):
        out = s.coach_tool("propose_plan_change", {"anyway": True, "ops": [
            {"action": "move", "session_id": today_id, "day": "tomorrow"}]},
            message=insist, athlete_words=insist)

    assert out["applicable"], (out.get("new_issues"), out["ops"])
    moves = {op["session_id"]: date.fromisoformat(op["new_date"]) for op in out["ops"]
             if op["op"] == "move_session"}
    assert moves[today_id] == tomorrow
    assert out["accepted"] and "adjusted" not in out
    seen = _athlete_sees(out)
    assert not ISO.search(seen) and not any(w in seen for w in CHECK_WORDS), seen

    preview = AdaptPreviewOut(**{k: v for k, v in out.items() if k in AdaptPreviewOut.model_fields})
    assert "accepted" not in preview.model_dump()  # never sent to the app
    saved = change_commit.commit(s.container.repo, s.container.catalog, SINGLE_USER_ID, preview)
    assert saved is not None and saved.applied
    after = {x.id: x.date for x in _plan(s, plan_id).all_sessions()}
    assert after[today_id] == tomorrow


def test_anyway_never_overrides_more_than_one_move(scenario):
    """`anyway` is for one move the athlete insists on; a change that isn't one move
    gets the usual way round (plan_fix), nothing accepted."""
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    _, today_id, _ = today_then_day_after(s)
    with i18n.use("fr"):
        out = s.coach_tool("propose_plan_change", {"anyway": True, "ops": [
            {"action": "move", "session_id": today_id, "day": "tomorrow"},
            {"action": "skip_session", "session_id": today_id}]},
            message=ASKED, athlete_words=ASKED)
    assert not out.get("accepted")
