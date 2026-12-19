"""A chat reply never claims a plan change the athlete can't see (DESIGN.md §7, §8).

The live failure on 0.9.0: with a proposal still on screen, the athlete wrote "I prefer
dumbbells or machines over barbells, and a time-based core routine at the end". The coach
answered "I've updated the proposal…", listed revised Thursday/Saturday sessions and
ended with "Nothing changes until you tap Apply", but no card came with it: no
propose_plan_change succeeded that turn. The model wrote the change in prose (copying the
shape of the server-written replies earlier in the conversation) instead of proposing it,
so there was nothing to apply.

A proposal exists only as a card. So when a turn ends with a reply that claims a change
and no proposal came out of it, the model gets one more round to actually propose it;
if it still doesn't, the reply is replaced by an honest one ("nothing changed").
"""

from __future__ import annotations

import re

from app import i18n
from app.models import effort

# Mentions of the card's Apply button, or of a proposal, are only true with a card.
# Each pattern reads English, French, German and Italian (the coach writes in the reader's language).
_APPLY = re.compile(
    r"\btap(?:ping)?\s+\W*apply\b|\bapply\W*\s+button\b|\bhit\s+\W*apply\b"
    r"|\b(?:appuy|touch|cliqu|tap)\w*\s+(?:sur\s+)?(?:le\s+bouton\s+)?\W*appliquer\b"
    r"|\bbouton\s+\W*appliquer\b"
    r"|\b(?:tipp|klick|drück)\w*\s+(?:auf\s+)?(?:den\s+)?(?:button\s+|knopf\s+)?\W*(?:übernehmen|anwenden)\b"
    r"|\b(?:übernehmen|anwenden)-?(?:button|knopf)\b"
    r"|\b(?:tocc|prem|clicc)\w*\s+(?:su\s+)?(?:il\s+(?:pulsante|tasto)\s+)?\W*applica\b"
    r"|\b(?:pulsante|tasto)\s+\W*applica\b",
    re.IGNORECASE)
_PROPOSAL = re.compile(
    r"\b(?:updated|revised|new)\s+proposal\b"
    r"|\b(?:updated|revised|changed)\s+(?:the|your|my)\s+proposal\b"
    r"|\bproposal\s+(?:is|has been)\s+(?:updated|revised|ready)"
    r"|\b(?:proposal|card)\s+below\b"
    r"|\bproposed\s+(?:change|session|plan)"
    r"|\bI(?:['’]ve|\s+have)?\s+(?:proposed|drafted)\b"
    r"|\b(?:nouvelle\s+proposition|proposition\s+(?:mise\s+à\s+jour|révisée|modifiée|prête))\b"
    r"|\b(?:mis|revu|modifié|changé)\s+(?:à\s+jour\s+)?(?:la|votre|ta|ma)\s+proposition\b"
    r"|\b(?:proposition|carte)\s+ci-dessous\b"
    r"|\bj['’]ai\s+(?:proposé|préparé)\b"
    r"|\b(?:neuer|überarbeiteter|aktualisierter|geänderter)\s+vorschlag\b"
    r"|\bvorschlag\s+(?:ist|wurde)\s+(?:jetzt\s+)?(?:aktualisiert|überarbeitet|angepasst|fertig)\b"
    r"|\b(?:vorschlag|karte)\s+(?:unten|darunter)\b"
    r"|\bich\s+(?:habe|hab)\s+(?:dir\s+)?(?:\S+\s+){0,3}?(?:vorgeschlagen|entworfen)\b"
    r"|\b(?:nuova\s+proposta|proposta\s+(?:aggiornata|rivista|modificata|pronta))\b"
    r"|\b(?:proposta|scheda)\s+(?:qui\s+)?sotto\b"
    r"|\bti\s+(?:ho\s+)?(?:proposto|preparato)\b",
    re.IGNORECASE,
)
# "I've updated / swapped / added … session" — a change to the plan, said as done.
_DONE_CHANGE = re.compile(
    r"\bI(?:['’]ve|\s+have)\s+(?:now\s+|also\s+)?"
    r"(?:updated|changed|reshaped|swapped|replaced|added|moved|removed|adjusted|rebuilt|"
    r"revised|reworked|tweaked|modified|switched|scheduled|built)\b"
    r"[^.\n]{0,100}?\b(?:plan|sessions?|workouts?|exercises?|routine|block|program(?:me)?)\b"
    r"|\bj['’]ai\s+(?:maintenant\s+|aussi\s+|également\s+)?"
    r"(?:mis\s+à\s+jour|modifié|changé|remplacé|ajouté|déplacé|retiré|supprimé|ajusté|reconstruit|"
    r"révisé|retravaillé|adapté|programmé|construit|échangé|raccourci|allégé)\b"
    r"[^.\n]{0,100}?\b(?:plan|séances?|entraînements?|exercices?|routine|bloc|programme|cycle)\b"
    # German puts the participle last: "Ich hab dein Workout am Montag angepasst".
    r"|\b(?:ich\s+(?:habe|hab)|(?:habe|hab)\s+ich)\s+[^.\n]{0,100}?\b(?:plan|trainingsplan|training|workouts?|übungen?|"
    r"woche|phase)\b[^.\n]{0,80}?\b(?:angepasst|geändert|getauscht|ausgetauscht|ersetzt|hinzugefügt|"
    r"verschoben|entfernt|gestrichen|umgebaut|umgestellt|aktualisiert|zusammengelegt|gekürzt|"
    r"eingeplant|erstellt|überarbeitet|leichter gemacht)\b"
    r"|\bho\s+(?:ora\s+|anche\s+|già\s+)?"
    r"(?:aggiornato|modificato|cambiato|sostituito|aggiunto|spostato|tolto|rimosso|eliminato|"
    r"adattato|ricostruito|rivisto|rifatto|programmato|creato|scambiato|accorciato|alleggerito|"
    r"ridotto|unito)\b"
    r"[^.\n]{0,100}?\b(?:programma|piano|allenament[oi]|esercizi[o]?|settimana|fase|scheda)\b",
    re.IGNORECASE,
)
# "I'll swap the hinge work out of Monday's session": a change promised for now, which
# exists only as a card (live eval sore_lower_back, 2026-11-28: no card came with it).
_WILL_CHANGE = re.compile(
    r"\bI(?:['’]ll|\s+will)\s+(?:now\s+|also\s+)?"
    r"(?:swap|replace|remove|take|drop|add|move|switch|change|update|adjust|cut)\b"
    r"[^.\n?]{0,100}?\b(?:sessions?|workouts?|exercises?|plan)\b(?![^.\n]*\?)"
    r"|\bje\s+(?:vais\s+(?:maintenant\s+|aussi\s+)?(?:remplacer|retirer|enlever|ajouter|déplacer|"
    r"changer|mettre\s+à\s+jour|ajuster|supprimer|réduire|échanger|modifier)"
    r"|(?:remplacerai|retirerai|ajouterai|déplacerai|changerai|ajusterai|supprimerai|modifierai))\b"
    r"[^.\n?]{0,100}?\b(?:séances?|entraînements?|exercices?|plan)\b(?![^.\n]*\?)"
    r"|\bich\s+(?:werde\s+(?:jetzt\s+|auch\s+)?[^.\n?]{0,100}?\b(?:workouts?|übungen?|training|plan)\b"
    r"[^.\n?]{0,60}?\b(?:tauschen|ersetzen|streichen|entfernen|hinzufügen|verschieben|ändern|anpassen|"
    r"kürzen)\b|(?:tausche|ersetze|streiche|entferne|verschiebe|ändere|passe|kürze|nehme)\b"
    r"[^.\n?]{0,100}?\b(?:workouts?|übungen?|training|plan)\b)(?![^.\n]*\?)"
    # German word order puts the verb before "ich": "Am Freitag tausche ich …".
    r"|\b(?:tausche|ersetze|streiche|entferne|verschiebe|ändere|passe|kürze|nehme)\s+ich\b"
    r"[^.\n?]{0,100}?\b(?:workouts?|übungen?|training|plan)\b(?![^.\n]*\?)"
    r"|\b(?:(?:ora\s+)?(?:sostituisco|tolgo|aggiungo|sposto|cambio|aggiorno|adatto|riduco|elimino)"
    r"|(?:sostituirò|toglierò|aggiungerò|sposterò|cambierò|aggiornerò|adatterò|ridurrò|eliminerò))\b"
    r"[^.\n?]{0,100}?\b(?:allenament[oi]|esercizi[o]?|programma|piano)\b(?![^.\n]*\?)",
    re.IGNORECASE,
)

# An offer that waits on the athlete ("tell me your dates and I'll move your workouts",
# "if you'd like, I'll add a session") promises nothing for now: no card is owed until they
# answer. Nudging it got a reply to the app's note instead of to the athlete (live chat
# 2026-12-05, "I didn't mean to change anything, no new card was coming").
_CONDITIONAL = re.compile(
    r"\b(?:if|once|whenever|when\s+you|tell\s+me|let\s+me\s+know|give\s+me|send\s+me"
    r"|say\s+the\s+word|just\s+say)\b"
    r"|\b(?:si|quand\s+(?:tu|vous)|dès\s+que|dis[-\s]moi|dites[-\s]moi|donne[-\s]moi"
    r"|donnez[-\s]moi|envoie[-\s]moi|indique[-\s]moi|indiquez[-\s]moi)\b"
    r"|\b(?:wenn|falls|sobald|sag\s+mir|sag\s+bescheid|gib\s+mir|schick\s+mir|lass\s+mich\s+wissen)\b"
    r"|\b(?:se|quando\s+(?:mi|vuoi)|appena|dimmi|fammi\s+sapere|mandami|indicami)\b",
    re.IGNORECASE,
)
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]*")


def _promises_now(reply: str) -> bool:
    """A sentence promising a plan change for now, not an offer that waits on the athlete."""
    return any(_WILL_CHANGE.search(s) and not _CONDITIONAL.search(s)
               for s in _SENTENCE.findall(reply))


# Tools that really do something during the turn: a reply about them ("I've added your
# workout from yesterday") is true without a proposal card.
ACTION_TOOLS = frozenset({"log_session", "log_extra_workout", "clear_limitation",
                          "plan_event", "cancel_event", "correct_logged_workout",
                          "record_exercise_preference"})

# Every note below is the app's, not the athlete's: the answer after it goes to the
# athlete as the reply to their own message, so it must never answer the note.
TO_ATHLETE = (" Your next message is shown to the athlete as your reply to what they wrote: "
              "don't mention this note or reply to it.")

NUDGE = (
    "[app] Your reply says the plan changed, but no propose_plan_change succeeded this "
    "turn, so nothing changed. Call "
    "propose_plan_change now with that change (find_exercises gives real exercise names). "
    "If part of it can't be expressed as exercises with sets and reps, "
    "propose the rest and say plainly what you left out. If you did not mean to change "
    "anything, answer again without saying that you did."
    + TO_ATHLETE
)

#: The athlete asked for a plan change and the reply came with no card and no action.
ASKED_NUDGE = (
    "[app] The athlete asked you to change their plan, and nothing changed this turn. Call propose_plan_change now with the change they asked for "
    "(find_exercises gives real exercise names; keep any sore or hurt area out of it). "
    "If you need one detail from them first, ask one short question instead. If it can't "
    "be done as asked, propose the closest change that works and say why in one line. "
    "Never answer with advice only, and never refuse."
    + TO_ATHLETE
)


def claims_change(reply: str, acted: set[str] | frozenset[str] = frozenset()) -> bool:
    """Whether `reply` tells the athlete a plan change was made or proposed.

    `acted` names the tools that succeeded this turn: after a real action (a logged
    workout, a cleared limitation, a Garmin send), "I've added…" describes that action, so
    only an explicit Apply / proposal mention still counts."""
    if _APPLY.search(reply) or _PROPOSAL.search(reply):
        return True
    if acted & ACTION_TOOLS:
        return False
    return bool(_DONE_CHANGE.search(reply) or _promises_now(reply))


def next_step(reply: str, *, has_card: bool, nudged: bool, acted: set[str],
              card_applicable: bool = True, left_out: bool = False) -> str:
    """What to do with a prose reply that ends a tool-loop round:

    - "accept": send it (a card came with it, or it claims nothing);
    - "nudge": ask the model once more to propose the change it described;
    - "replace": it still claims a change with no card: send `unbacked_reply` instead;
    - "blocked_nudge" / "blocked_replace": the same for a reply that says "tap Apply" on a
      card that can't be applied (live run 2026-11-28, timed core finisher);
    - "apply_nudge": the reply asks them to tap Apply, but the change is saved with it;
    - "left_out_nudge": the card leaves out a step the athlete named in this message
      (`named_but_unchanged`): one more round to include it, then the card stands;
    - "checks_nudge" / "checks_replace": the reply quotes the plan checks or an ISO date."""
    if has_card and not card_applicable:
        # The card can't be applied, so the athlete won't see it: one more round to find a
        # version that works; then a reply that still points at the card, or quotes the
        # checks, is replaced (users never see the checks' words).
        if not nudged:
            return "blocked_nudge"
        return "blocked_replace" if _APPLY.search(reply) or quotes_checks(reply) else "accept"
    if has_card and card_applicable and left_out and not nudged:
        return "left_out_nudge"
    if has_card and card_applicable and _APPLY.search(reply):
        # The change is saved with this reply: there is nothing to tap.
        return "checks_replace" if nudged else "apply_nudge"
    if quotes_checks(reply):
        return "checks_replace" if nudged else "checks_nudge"
    if has_card or not claims_change(reply, acted):
        return "accept"
    return "replace" if nudged else "nudge"


BLOCKED_NUDGE = (
    "[app] The change failed the plan's checks, so the athlete will not see that card (see "
    "new_issues in the propose_plan_change result). They came with a problem: solve it. "
    "Propose a version that passes and still gives them what they want (another day, also "
    "moving the next workout, fewer sets, a different exercise). If nothing fits, tell them "
    "in one plain sentence why (blocked_why) and offer two concrete options. Never quote the "
    "checks, their numbers or ISO dates, and don't say anything changed."
    + TO_ATHLETE
)

WAY_OUT_NUDGE = (
    "[app] You couldn't make that change this turn, and nothing in the plan changed. Don't "
    "call any tool now. In one or two short sentences, say plainly that you couldn't do "
    "exactly that, and offer the closest thing you can do that still gives them what they "
    "want (another exercise, another day, a smaller change): something the plan can really "
    "hold. End with a 'Quick replies:' line whose first reply asks for that alternative. "
    "Never say anything changed, and never mention the checks, ids, tools or the app."
    + TO_ATHLETE
)
APPLY_NUDGE = (
    "[app] Your reply asks the athlete to apply or confirm the change, but it is saved "
    "when you reply: there is nothing to tap. Rewrite it: what you changed, as done, and "
    "why, in one or two short sentences."
    + TO_ATHLETE
)

CHECKS_NUDGE = (
    "[app] Your reply repeats the plan checks' own words or an ISO date. The athlete must "
    "never see those. Rewrite it in plain words, in their language: what you changed and, "
    "in one short sentence, why."
    + TO_ATHLETE
)


def checks_reply(out: dict | None) -> str:
    """What replaces a reply that still quotes the checks after one more round."""
    if out and out.get("applicable") and out.get("adjusted"):
        return out["adjusted"]
    if out and not out.get("applicable"):
        return blocked_reply(out)
    return i18n._("Done: the card below shows what changed.") if out \
        else i18n._("Sorry, my answer got lost on the way. Could you ask me that again?")


#: The plan checks' own words (app/coach/safety.py) and ISO dates: for the coach model,
#: never for the athlete (a French reply pasted "chest is trained on
#: back-to-back days (2026-12-01 and 2026-12-02); allow ~48h recovery").
_CHECK_WORDS = re.compile(
    r"safety/coherence|back-to-back days|allow ~?48 ?h|hard sets \(>|/wk ceiling|"
    r"set increase\)|progress more gradually|in one session is excessive|has no exercises\.|"
    r"\b\d{4}-\d{2}-\d{2}\b",
    re.IGNORECASE,
)


def mentions_apply(reply: str) -> bool:
    """Whether a reply tells the athlete to tap Apply (there is no such button)."""
    return bool(_APPLY.search(reply))


def quotes_checks(reply: str) -> bool:
    """Whether a reply repeats the plan checks' words or an ISO date."""
    return bool(_CHECK_WORDS.search(reply))


def left_out_nudge(lines: list[str]) -> str:
    """The extra round for a card that leaves out a step the athlete named."""
    return ("[app] Before this change is saved: it leaves out something they named "
            "in this message. " + " ".join(lines) + " Call propose_plan_change again with "
            "the whole change they described, then answer." + TO_ATHLETE)


def blocked_reply(out: dict) -> str:
    """The reply when, after one more round, the coach still points at a card that can't
    be applied or quotes the checks: why in plain words, in the athlete's language, and
    what they can say next (the card itself isn't shown)."""
    from app.coach import plan_fix

    why = out.get("blocked_why") or plan_fix.blocked_words(out.get("new_issues") or [])
    return why + " " + i18n._("Tell me what matters most to you here and I'll find another way.")


def unbacked_reply(failures: list[dict], pending: bool = False) -> str:
    """The honest reply when the coach described a change it never made. (`pending` is
    no longer used: a change is saved in the turn it is made, so none waits on screen.)"""
    text = i18n._("Sorry, I couldn't make that change, so your plan hasn't changed.")
    why = failure_reason(failures)
    if why:
        text += " " + i18n._("What went wrong: {why}.", why=why)
    # Parsed into the chips by quick_replies.split_trailer, like a model's own trailer.
    return text + "\nQuick replies: " + i18n._("Show me the plan") + " | " + i18n._("Never mind")


#: A tool's reasons are written for the model: ids, tool names, op names and hints such as
#: "(find_exercises lists real names)". The athlete gets only the reasons that make sense
#: to them, reworded (coach eval `knee_lunges`, 2026-11-26: the out-of-rounds reply pasted
#: "find_exercises lists real names" and "the knee the athlete needs to protect").
_INTERNAL_REASON = re.compile(
    r"(_id\b|\bid\b|nothing to change|give the exercises|unknown action|invalid op|expected_version|\bversion\b|failed on the server|invalid input at)",
    re.IGNORECASE,
)
_OP_PREFIX = re.compile(r"^\s*[a-z_]+:\s+")
_TOOL_HINT = re.compile(r"\s*\([^)]*\b[a-z]+_[a-z_]+\b[^)]*\)")


_VERBS = {"needs": "need", "has": "have", "is": "are", "hasn't": "haven't", "trains": "train",
          "doesn't": "don't", "said they'd": "said you'd"}


def _for_athlete(reason: str) -> str:
    text = _TOOL_HINT.sub("", _OP_PREFIX.sub("", reason.strip()))
    text = re.sub(r"\bthe athlete (needs|has|is|hasn't|trains|doesn't|said they'd)(?!\w)",
                  lambda m: "you " + _VERBS[m[1]], text)
    text = re.sub(r"\bthe athlete's\b", "your", text)
    text = re.sub(r"\bthe athlete\b", "you", text)
    return _translated(text.strip(" ;."))


# The plan checks' reasons as the athlete reads them (`_for_athlete`), in their language:
# the checks write English for the coach; the athlete gets these sentences translated.
# A reason none of these reads stays as written.
_WHY = (
    (re.compile(r"^needs (?P<equipment>.+), which isn't in your equipment$"),
     i18n.N_("needs {equipment}, which isn't in your equipment")),
    (re.compile(r"^needs (?P<equipment>.+), which you haven't said you have$"),
     i18n.N_("needs {equipment}, which you haven't said you have")),
    (re.compile(r"^loads the (?P<regions>.+) you need to protect$"),
     i18n.N_("puts strain on the {regions} you need to protect")),
    (re.compile(r"^you said you'd rather avoid (?P<avoid>.+)$"),
     i18n.N_("you said you'd rather avoid {avoid}")),
    (re.compile(r"^isn't done seated, and you train seated$"),
     i18n.N_("isn't done seated, and you train seated")),
    (re.compile(r"^an expert-level skill \(only for advanced lifters\)$"),
     i18n.N_("an expert-level skill (only for very experienced people)")),
    (re.compile(r"^(?P<exercise>.+) is already in that session$"),
     i18n.N_("{exercise} is already in that workout")),
    (re.compile(r"^(?P<exercise>[^:]+): (?P<asked>\d+) sets is out of range, used (?P<used>\d+)$"),
     i18n.N_("{exercise}: {asked} sets is too many, so I used {used}")),
    (re.compile(r"^no suitable substitute for (?P<exercise>.+)$"),
     i18n.N_("nothing fits in place of {exercise}")),
    (re.compile(r"^'?(?P<exercise>.+?)'? isn't in the exercise catalog(?: \([^)]*\))?(?:; closest: .*)?$"),
     i18n.N_("{exercise} isn't an exercise I know")),
)
_LEFT_OUT = re.compile(r"^left out (?P<exercise>.+?)(?: \((?P<day>[^()]+)\))?: (?P<why>.+?)"
                       r"(?:; these pass instead: (?P<alts>.+))?$")


_ISSUE = re.compile(r"^(?P<exercise>[^:]+): (?P<why>.+)$")


def shown_issue(issue: str) -> str:
    """A plan check's issue ("Barbell Back Squat: needs barbell, which isn't in the
    athlete's equipment") in the reader's language; English stays as written."""
    if i18n.current() == i18n.SOURCE:
        return issue
    m = _ISSUE.match(issue)
    if m is None:
        return _for_athlete(issue)
    return f"{m['exercise']}: {_for_athlete(m['why'])}"


#: Body regions the checks protect (app.coach.safety.REGION_MUSCLES), as the reader reads them.
_REGIONS = {
    "lower back": i18n.N_("your lower back"), "back": i18n.N_("your back"),
    "knee": i18n.N_("your knee"), "hip": i18n.N_("your hip"),
    "shoulder": i18n.N_("your shoulder"), "elbow": i18n.N_("your elbow"),
    "wrist": i18n.N_("your wrist"), "hamstring": i18n.N_("your hamstring"),
    "quad": i18n.N_("your thigh"), "glute": i18n.N_("your glutes"),
    "calf": i18n.N_("your calf"), "chest": i18n.N_("your chest"),
    "bicep": i18n.N_("your biceps"), "tricep": i18n.N_("your triceps"),
    "legs": i18n.N_("your legs"),
}


def _why(text: str) -> str:
    for pattern, template in _WHY:
        if m := pattern.match(text):
            values = m.groupdict()
            if "regions" in values:
                values["regions"] = i18n.join_and([
                    i18n._(_REGIONS[r]) if r in _REGIONS else r for r in values["regions"].split(", ")])
            return i18n._(template, **values)
    return text


def _translated(text: str) -> str:
    if i18n.current() == i18n.SOURCE:
        return text
    m = _LEFT_OUT.match(text)
    if m is None:
        return _why(text)
    out = (i18n._("left out {exercise} ({day}): {why}", exercise=m["exercise"], day=m["day"],
                  why=_why(m["why"])) if m["day"] else
           i18n._("left out {exercise}: {why}", exercise=m["exercise"], why=_why(m["why"])))
    if m["alts"]:
        out += "; " + i18n._("these fit instead: {exercises}", exercises=m["alts"])
    return out


def failure_reason(failures: list[dict]) -> str:
    """One plain line for the athlete from the last failed tool call of the turn, or "".
    Reasons only the model can act on (unknown ids, empty ops) are left out."""
    last = failures[-1] if failures else None
    if last is None:
        return ""
    raw = [str(d) for d in last.get("dropped") or [] if d] or [
        str(last.get("detail") or last.get("rejected_reason") or "")]
    return "; ".join(athlete_reasons(raw))


def _known(reason: str) -> bool:
    """Whether a reason (as `_for_athlete` reads it before translating) has its sentence
    in the catalog (`_WHY`, `_LEFT_OUT`)."""
    text = _TOOL_HINT.sub("", _OP_PREFIX.sub("", reason.strip()))
    text = re.sub(r"\bthe athlete(?:'s)?\b", "you", text).strip(" ;.")
    m = _LEFT_OUT.match(text)
    if m is not None:
        text = m["why"]
    return any(p.match(text) for p, _ in _WHY)


def athlete_reasons(reasons: list) -> list[str]:
    """The tool's reasons the athlete can act on, in their words (see `_INTERNAL_REASON`).
    A reason with an ISO date is left out, and so, in another language, is one with no
    translated sentence: the athlete never reads the tool's English (the coach
    model still reads every reason and answers for it)."""
    kept = []
    for r in reasons:
        text = str(r) if r else ""
        if not text or _INTERNAL_REASON.search(text) or _ISO_DATE.search(text):
            continue
        if i18n.current() != i18n.SOURCE and not _known(text):
            continue
        kept.append(_for_athlete(text))
    return [k for k in kept if k]


_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


# ---------------------------------------------------------------- effort jargon
# Effort is "2–3 reps in reserve", never RIR/RPE or gym slang ("in the tank", "to failure").
# The prompt says so, yet research text the coach reads and athletes' own questions ("do I
# need to train to failure?") pull the slang back in (nightly evals 2026-12-18/19). Any
# reply carrying it gets one more round to say it in the app's words.
EFFORT_NUDGE = (
    "[app] Your last message used effort jargon (RIR, RPE, 'in the tank', 'to failure' or "
    "a translation of them), even if the athlete or the research used it. Write the same "
    "answer again, saying effort as how many reps in reserve ('stop with 2–3 reps in "
    "reserve')."
    + TO_ATHLETE
)


def effort_jargon(reply: str) -> bool:
    """Whether `reply` says effort in jargon, in any language the coach writes."""
    return any(p.search(reply) for p in effort.JARGON.values())


# ---------------------------------------------------------------- blank replies
# A reply can be all scaffolding: only a "Quick replies:" line and/or citation tags. Both
# are stripped before the athlete sees it, which left an empty chat bubble (coach eval
# `never_squats`, first live run: search_knowledge, then a reply with no visible text).
_CITE = re.compile(r"\[\s*source\s*:[^\]]*\]", re.IGNORECASE)

BLANK_NUDGE = (
    "[app] Your last message had no text for the athlete (only quick replies or source "
    "tags, which the app strips). Answer the athlete now in plain words."
    + TO_ATHLETE
)
BLANK_REPLY = i18n.N_("Sorry, my answer got lost on the way. Could you ask me that again?")  # shown with _()


def is_blank(reply: str) -> bool:
    """Whether nothing of `reply` would be left for the athlete to read."""
    from app.coach.quick_replies import split_trailer

    visible = _CITE.sub("", split_trailer(reply)[0])
    return not re.search(r"\w", visible)


# Setup (onboarding): only the app builds the first plan. Seen live 2026-11-27: a typed
# go-ahead at the recap card answered "Done — your 4-week plan is set" with no plan built.
_PLAN_BUILT = re.compile(
    r"^\W*(?:all\s+)?done\b"
    r"|\b(?:plan|it)(?:['’]s|\s+is|\s+has\s+been)\s+(?:now\s+)?(?:built|set|ready|done|"
    r"created|good to go|all set)\b"
    r"|\bI(?:['’]ve|\s+have)\s+(?:now\s+)?(?:built|created|made|set\s+up|put together)\b"
    r"[^.\n]{0,40}?\bplan\b"
    r"|\bbuilding\s+(?:your|the)\s+(?:\d+-week\s+)?plan\s+now\b"
    r"|^\W*(?:c['’]est\s+)?(?:fait|terminé)\b"
    r"|\b(?:plan|programme|entraînement|il)\s+est\s+(?:maintenant\s+)?(?:prêt|construit|créé|en\s+place|fait)\b"
    r"|\bj['’]ai\s+(?:maintenant\s+)?(?:construit|créé|préparé|mis\s+en\s+place|élaboré)\b"
    r"[^.\n]{0,40}?\bplan\b"
    r"|\bje\s+(?:construis|prépare|crée)\s+(?:votre|ton|le)\s+(?:plan|programme|entraînement)\b"
    r"|^\W*(?:erledigt|fertig)\b"
    r"|\b(?:plan|trainingsplan|training)\s+ist\s+(?:jetzt\s+)?(?:fertig|bereit|erstellt|startklar|steht)\b"
    r"|\bich\s+(?:habe|hab)\s+(?:dir\s+)?(?:jetzt\s+)?(?:dein\w*\s+|den\s+|das\s+)?"
    r"(?:plan|trainingsplan|training)\s+(?:erstellt|gebaut|zusammengestellt)\b"
    r"|\bich\s+(?:erstelle|baue)\s+(?:dir\s+)?(?:jetzt\s+)?(?:dein\w*\s+|den\s+|das\s+)?"
    r"(?:plan|trainingsplan|training)\b"
    r"|^\W*(?:fatto|finito)\b"
    r"|\b(?:programma|piano)\s+(?:è\s+)?(?:ora\s+)?(?:pronto|creato|fatto)\b"
    r"|\bho\s+(?:ora\s+|già\s+)?(?:creato|preparato|costruito|messo\s+a\s+punto)\b"
    r"[^.\n]{0,40}?\b(?:programma|piano)\b"
    r"|\b(?:sto\s+(?:creando|preparando)|creo|preparo)\s+(?:ora\s+)?(?:il\s+tuo|il)\s+(?:programma|piano)\b",
    re.IGNORECASE,
)


def claims_plan_built(reply: str) -> bool:
    """Whether a setup reply says the plan was built (or is being built right now)."""
    return bool(_PLAN_BUILT.search(reply or ""))


# A promise to shape training around something the plan can't act on yet (2026-11-29, the
# first outside tester: the setup reply promised "accessible workouts" for a wheelchair
# user, and the plan then had standing exercises). The coach may say it noted it, never
# that the plan will do it.
_PROMISE = re.compile(
    r"\b(?:I(?:['’]ll|\s+will)|we(?:['’]ll|\s+will)|(?:the|your)\s+plan\s+will|"
    r"(?:it|they|workouts?|exercises?)\s+will\s+be|I\s+can|let\s+me|make\s+sure|ensure)\b"
    r"[^.\n?]{0,90}?"
    r"\b(?:tailor|adapt|adjust|modif|design|build|creat|focus|accessib|suitable|safe|"
    r"seated|chair|account|work\s+around|plan\s+around|keep\s+(?:it|them|everything))"
    r"|\b(?:je\s+vais|nous\s+allons|(?:le|votre|ton)\s+(?:plan|programme|entraînement|cycle)\s+(?:va|sera)|(?:les\s+)?(?:séances|exercices)\s+"
    r"seront|je\s+peux|je\s+veillerai|je\s+m['’]assurerai|laissez-moi|laisse-moi)\b"
    r"[^.\n?]{0,90}?"
    r"\b(?:adapt|ajust|modifi|conç|concev|construi|cré|accessib|sûr|assis|chaise|tenir\s+compte|"
    r"compos)"
    r"|\b(?:ich\s+werde|ich\s+kann|wir\s+werden|(?:dein|der|das)\s+(?:plan|trainingsplan|training)\s+wird|"
    r"(?:die\s+)?(?:workouts|übungen)\s+werden|ich\s+sorge\s+dafür|lass\s+mich)\b"
    r"[^.\n?]{0,90}?"
    r"\b(?:anpass|abstimm|gestalt|erstell|bau|zugänglich|sicher|sitzend|im\s+sitzen|stuhl|"
    r"berücksichtig|rücksicht)"
    r"|\b(?:farò|faremo|posso|mi\s+assicurerò|(?:il\s+(?:tuo\s+)?)?(?:programma|piano)\s+sarà|"
    r"(?:gli\s+)?(?:allenamenti|esercizi)\s+saranno|lascia\s+che)\b"
    r"[^.\n?]{0,90}?"
    r"\b(?:adatt|modific|progett|costru|cre|accessib|sicur|sedut|sedia|tener\s+conto)",
    re.IGNORECASE,
)
_UNSUPPORTED = re.compile(
    # Training seated is planned now (population.trains_seated.v1): "I'll keep your
    # workouts seated" is true. "Accessible", a disability or a condition still isn't.
    r"\b(?:accessib\w*|disabilit\w*|"
    r"paraplegi\w*|tetraplegi\w*|quadriplegi\w*|amput\w*|prosthe\w*|mobility\s+aid|"
    r"medication|medicines?|diabet\w*|asthma|arthritis|osteopor\w*|heart\s+condition|"
    r"blood\s+pressure|epilep\w*|multiple\s+sclerosis|parkinson\w*|condition|"
    r"handicap\w*|paraplég\w*|tétraplég\w*|prothès\w*|fauteuil\s+roulant|médicament\w*|"
    r"diabèt\w*|asthme|arthrite|arthrose|ostéopor\w*|cardiaque|tension\s+artérielle|épilep\w*|"
    r"sclérose|maladie|"
    r"barrierefrei\w*|behinderung\w*|querschnitt\w*|amputi\w*|prothese\w*|rollstuhl\w*|"
    r"medikament\w*|asthma|osteopor\w*|herzerkrankung\w*|herzkrank\w*|blutdruck|"
    r"multiple\s+sklerose|erkrankung\w*|krankheit\w*|"
    r"accessibil\w*|disabilit\w*|paraplegi\w*|amputat\w*|protesi|sedia\s+a\s+rotelle|farmac\w*|"
    r"diabet\w*|asma|artrite|artrosi|osteopor\w*|cardiopat\w*|pressione\s+(?:alta|arteriosa)|"
    r"epiless\w*|sclerosi|malatti\w*|patologi\w*)\b",
    re.IGNORECASE,
)


def promises_unsupported(reply: str) -> bool:
    """True when a setup reply promises to shape the plan around something the plan has
    no rule for yet (a disability, a medical condition, medicines): only what the code
    does may be promised; the app says the honest line itself (app/coach/setup_turn.py)."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", reply or ""):
        if _UNSUPPORTED.search(sentence) and _PROMISE.search(sentence):
            return True
    return False
