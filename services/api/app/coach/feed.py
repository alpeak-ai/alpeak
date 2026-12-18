"""The coach feed — coach-initiated chat messages (DESIGN.md §3, §7, §11).

Chat has one main conversation per user (`MAIN_CONVERSATION_ID`): the UI opens it, the
user talks in it, and the coach posts to it on its own initiative — the post-pull review
and, after every Garmin analysis pass, a message saying the analysis is done and what it
learned. `GET /chat/messages` exposes that conversation so the UI can show those messages.

`post_assistant_message` is idempotent against exact repeats (a scheduler re-run that
produces the same text doesn't double-post).
"""

from __future__ import annotations

from functools import cache

from app import i18n
from app.data.dedupe import effective_observations
from app.data.repository import Repository
from app.models import SINGLE_USER_ID, ChatMessage, ChatRole, TraitStatus, normalize_trait_value
from app.tenancy import conversation_key

# The conversation the chat UI and the coach-initiated messages share.
# Each user has their own: stored under `tenancy.conversation_key(user_id, "main")`.
MAIN_CONVERSATION_ID = "main"

# The onboarding analysis message (`analysis_done_message`). It is spoken like a coach,
# not like an app: what was seen and what it means for training — no trait counts.
# `_HISTORY_MARKER` marks the message that reported real strength history; older wording
# ("Garmin analysis done — … from your Garmin history.") is still recognised so a database
# with an old announcement doesn't get a second one.
_ANALYSIS_PREFIXES = ("Garmin analysis", "I've been through your Garmin history",
                      "Garmin is connected", "From your Garmin history",
                      "Got your Garmin history")
_HISTORY_MARKER = i18n.N_("your Garmin history")
# The same messages as written in the other languages (their start, before any value).
_SAID = (i18n.N_("Garmin is connected. I'll learn from your workouts as they come in."),
         i18n.N_("Got your Garmin history. I'll use your recent workouts to set starting weights."),
         i18n.N_("From your Garmin history: {facts}."),
         i18n.N_("I've been through your Garmin history: {sessions}. Here's what I see."),
         i18n.N_("Garmin is connected, but I don't see any strength workouts there yet. I'll "
                 "learn from them as they come in."))


@cache
def _prefixes() -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(message starts, history markers) in every language the app writes."""
    starts, markers = list(_ANALYSIS_PREFIXES), [_HISTORY_MARKER]
    for lang in i18n.SUPPORTED:
        if lang == i18n.SOURCE:
            continue
        with i18n.use(lang):
            starts += [i18n._(s).split("{", 1)[0].split(":", 1)[0].split(".", 1)[0] for s in _SAID]
            markers.append(i18n._(_HISTORY_MARKER))
    return tuple(s for s in starts if s), tuple(markers)


def is_analysis_message(text: str) -> bool:
    """True for the onboarding "I went through your Garmin data" message (any wording,
    any language)."""
    return text.startswith(_prefixes()[0])


def _has_marker(text: str) -> bool:
    return any(m in text for m in _prefixes()[1])


def mentions_history_announcement(text: str) -> bool:
    """True for the onboarding message that reported real strength history."""
    return is_analysis_message(text) and _has_marker(text)


def post_assistant_message(
    repo: Repository,
    text: str,
    conversation_id: str = MAIN_CONVERSATION_ID,
    *,
    user_id: str = SINGLE_USER_ID,
    quick_replies: list[dict[str, str]] | None = None,
) -> ChatMessage | None:
    """Append an assistant message to `user_id`'s feed. Returns None (and posts nothing)
    when the last message in the conversation is already this exact text (dedupe on
    re-runs). `quick_replies`: the answers to tap under it (a check-in)."""
    conversation_id = conversation_key(user_id, conversation_id)
    text = text.strip()
    if not text:
        return None
    recent = repo.get_messages(conversation_id)[-1:]
    if recent and recent[-1].content.strip() == text:
        return None
    return repo.append_message(
        ChatMessage(conversation_id=conversation_id, role=ChatRole.assistant, content=text,
                    quick_replies=quick_replies or None)
    )


def analysis_done_message(
    repo: Repository,
    user_id: str,
    observations_ingested: int,
    ingest_detail: str = "",
) -> str | None:
    """Build the "I'm done analysing your Garmin data" message after a profile rebuild
    (DESIGN.md §7 Phase A, §11 deep analysis on sync).

    It is an onboarding message: it goes out once, after the first import that found
    strength history. Routine daily syncs always bring new observations (recovery
    snapshots, the latest workout), so "new data" is not a reason to repeat it — the
    athlete would get the same summary every morning. An earlier announcement that found
    no strength sessions (empty first pull) does not count, so the summary still comes
    when the history actually arrives. Returns None when there is nothing to announce.

    Before any plan exists the history goes into the onboarding instead
    (`onboarding.history_arrived`): one confirm message for the questions it answers, so
    the athlete never gets both that and this summary."""
    traits = [
        t for t in repo.list_traits(user_id)
        if t.status not in (TraitStatus.rejected, TraitStatus.superseded)
    ]
    sessions = _strength_session_count(repo, user_id)
    announced = [
        m.content for m in repo.get_messages(conversation_key(user_id, MAIN_CONVERSATION_ID))
        if m.role == ChatRole.assistant and is_analysis_message(m.content)
    ]
    summary = repo.get_summary(conversation_key(user_id, MAIN_CONVERSATION_ID))
    if (summary is not None and summary.history_announced) or any(
        _has_marker(text) for text in announced
    ):
        return None  # the onboarding summary already went out (maybe since pruned)
    if announced and not sessions:
        return None  # still nothing to report beyond the first empty announcement
    user = repo.get_user_model(user_id)
    if user.onboarding_history is not None:
        return None  # the history was taken in by the onboarding (its confirm message)
    if not repo.list_plans(user_id):
        from app.coach import onboarding

        return onboarding.history_arrived(repo, user, sessions)

    by_key = {t.key: t for t in traits}
    summary = _summary_lines(by_key, sessions)
    if sessions:
        lines = [i18n._(_SAID[3], sessions=i18n.ngettext(
            "{n} strength workout", "{n} strength workouts", sessions))]
    else:
        lines = [i18n._(_SAID[4])]
    lines.extend(summary)
    if summary:
        lines.append(i18n._("Tell me if any of that is off, and I'll shape your training around it."))
    return "\n".join(lines)

def _val(by_key: dict, key: str):
    t = by_key.get(key)
    return None if t is None else normalize_trait_value(t.key, t.value)


def _strength_session_count(repo: Repository, user_id: str) -> int:
    from app.data.observation import ObservationQuery

    n = 0
    for o in effective_observations(repo, ObservationQuery(user_id=user_id)):
        kind = o.payload.get("kind")
        if o.payload.get("type") != "set" and str(getattr(kind, "value", kind)) == "strength":
            n += 1
    return n


def strength_session_count(repo: Repository, user_id: str) -> int:
    """Strength workouts in the athlete's synced history."""
    return _strength_session_count(repo, user_id)


#: Strength sessions in the history before the coach describes a weekly pattern (how
#: often, which days, how long): one or two sessions show no habit.
PATTERN_SESSIONS = 3


def _summary_lines(by_key: dict, sessions: int = PATTERN_SESSIONS) -> list[str]:
    """A coach's read of the profile in plain words — never raw trait keys (§7 Phase A)."""
    out: list[str] = []
    freq = _val(by_key, "avg_sessions_per_week")
    days = _val(by_key, "primary_training_days")
    minutes = _val(by_key, "session_minutes")
    if freq and sessions >= PATTERN_SESSIONS:
        n = max(1, round(freq))
        line = "- " + i18n.ngettext("You train about {n} time a week", "You train about {n} times a week", n)
        if isinstance(days, list) and days:
            order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
            line += ", " + i18n._("mostly {days}", days=", ".join(
                i18n.day_name(d) for d in sorted(days, key=lambda d: order.index(d)
                                                 if d in order else 7)))
        if minutes:
            line += ", " + i18n._("workouts around {minutes} min", minutes=minutes)
        out.append(line + ".")
    top = _val(by_key, "preferred_exercises")
    if isinstance(top, list) and top:
        out.append("- " + i18n._("Your regular exercises: {lifts}.", lifts=", ".join(top[:3])))
    maxes = sorted(
        ((t.metadata.get("exercise") or k.split(":", 1)[1].replace("_", " ").title(), t.value)
         for k, t in by_key.items()
         if k.startswith("e1rm:") and t.status == TraitStatus.active
         and isinstance(t.value, int | float)),
        key=lambda kv: -kv[1],
    )[:3]
    if maxes:
        out.append("- " + i18n._("Estimated heaviest single rep: {lifts}.", lifts=", ".join(
            f"{n} ~{v:.0f} kg" for n, v in maxes)))
    hrv, rhr, z = (_val(by_key, k) for k in ("hrv_baseline_ms", "rhr_baseline_bpm", "hrv_readiness"))
    if hrv or rhr:
        parts = []
        if hrv:
            parts.append(i18n._("heart rate variability around {ms} ms", ms=f"{hrv:.0f}"))
        if rhr:
            parts.append(i18n._("resting heart rate around {bpm} bpm", bpm=f"{rhr:.0f}"))
        line = "- " + i18n._("Recovery: {readings}", readings=", ".join(parts))
        if isinstance(z, int | float) and z <= -1.0:
            line += i18n._(", and your recovery readings are well below your usual lately, so "
                           "recovery looks stretched")
        out.append(line + ".")
    idle = _val(by_key, "days_since_training")
    if _val(by_key, "detraining_flag") is True and isinstance(idle, int):
        out.append("- " + i18n._("It's been {days} days since your last workout, so I'll ease you "
                                 "back in.", days=idle))
    exp = _val(by_key, "experience_level")
    if exp:
        label = {"returning": i18n.N_("someone coming back to training"), "beginner": i18n.N_("a beginner"),
                 "intermediate": i18n.N_("intermediate"),
                 "advanced": i18n.N_("advanced")}
        shown = i18n._(label[str(exp)]) if str(exp) in label else str(exp)
        out.append("- " + i18n._("From your history I'd call you {level}. Sound right?", level=shown))
    return out
