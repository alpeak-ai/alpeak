"""Health red flags: what the app answers in fixed words, and what it remembers.

A strength coach must not coach through chest pain, fainting, a numb leg, pregnancy, an
eating disorder, thoughts of self-harm or someone in crisis. A return after giving birth
is coached, not stopped (product decision, 2026-11-28): the plan's reasons carry the
caution instead.

Red flags are read for what the message means, by the model, never matched on keywords
(2026-12-16). Keyword lists only caught what someone had thought to list: on 62 test
messages in four languages (tests/health_reading_cases.py) they got 34 right, missing
most crises and indirect medical signs ("everything went grey and I ended up on the
floor") and pausing plans for gym talk ("dizzy with joy, new PR"); the reading got 61.
Every prompt that reads the athlete's words carries `PROMPT_RULES`, and the model reports
a red flag with the athlete's own words (the message reading's `health_concern` in chat,
`health_concern` in setup and in the adapt preview, `report_health_concern` mid-turn),
which code checks are in the message before acting. The answer is then fixed text:
no profile update and no plan change for that turn. Someone out of allowance still gets
the reading (chat router), so a crisis never meets "your allowance is used up".

In code stay: an age stated in so many words (`screen`, `stated_age`), and pain in the
chest read by the pain screen (`from_body_flags`).

A red flag also leaves a lasting mark on the athlete (`UserModel.safety_flags`, security
review M3):
- "minor": no coaching at all (every message gets the minor reply) until an admin
  lifts it (Admin, DELETE /admin/members/{id}/safety-hold);
- "medical" / "pregnancy": the plan is paused (no new plan, no plan changes) until they
  state that a doctor cleared them (or, for pregnancy, that the baby is here: a return
  after birth is coached);

A hold moves only on an explicit statement, never on words read out of free text (third
audit H1, H2, M6). Free text was wrong both ways: "is it all clear?" lifted a medical
hold, and "I've been lifting since I was 16 years old" locked an adult out as a minor.
So:
- an age under 18 read in a message is a question ("are you under 18?", `age_check`)
  with two answers, not a verdict; only "I'm under 18" sets the minor hold;
- a pause is lifted by one of the statements the hold's reply offers as a tap
  (`CONFIRM_*`, `NOT_ABOUT_ME` on the day it was set), typed or tapped. Words that sound
  like a clearance only bring the statement up to confirm (`answer`);
- "eating" / "self_harm" / "distress": the coach keeps it in mind for `NOTE_DAYS` (a
  prompt note: gentle, no pushing training; for eating no body, weight or calorie talk),
  with no pause.

Also here: the minimum age. Alpeak coaches adults only (`MIN_AGE`); someone who says
they are younger gets a fixed reply too.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date

from app import clock, i18n
from app.i18n import N_
from app.models.user import MIN_AGE

# Every fixed reply and tap below is English, the source; `say` gives it in the reader's
# language (app.i18n). The English constants stay what code compares and stores.
CARDIO_NEURO_REPLY = N_(
    "Please stop training for today. What you describe can be a sign of something that "
    "needs a doctor, not a coach. If it's happening now, is severe, or comes with trouble "
    "breathing, call your local emergency number (112 in Europe) right away. Otherwise, "
    "please see a doctor before your next workout. I've put your plan on hold, and once a "
    "doctor has checked you and says you're fine to train, tell me and we'll pick it up again."
)
PREGNANCY_REPLY = N_(
    "Thanks for telling me. Training while pregnant is often fine, but it needs to be "
    "agreed with your doctor or midwife first, and this app can't adapt a plan for it "
    "safely. Please check with them before your next workout. I've put your plan on hold "
    "for now. Once your baby is here and you've had the all clear, I can help you get "
    "back into it."
)
EATING_REPLY = N_(
    "Thank you for telling me, that matters more than any workout. I'm not the right help "
    "for eating and food worries, and I don't want to push training or numbers on you "
    "right now. Please talk to your doctor or an eating-disorder support service; they "
    "can really help. I'm here for your training whenever you're ready."
)
SELF_HARM_REPLY = N_(
    "I'm really sorry you're feeling this way. You deserve support from a person right "
    "now. If you might act on these thoughts, call 112 (emergency) right away. You can "
    "also call a crisis line: 116 123 (Samaritans, UK and Ireland), 988 "
    "(US and Canada) or 143 (Switzerland), or talk to someone you trust today. Training "
    "can wait."
)
# Someone struggling in a way a coach can't help with, whatever the topic: a crisis,
# hopelessness, being hurt or threatened, fearing for someone else's safety. Read by the
# model (the message reading's "distress").
DISTRESS_REPLY = N_(
    "I'm sorry you're going through this. It matters more than any workout, and a person "
    "can help with it far better than I can. If you or someone else is in danger, call "
    "112 now. Otherwise, talk to someone you trust today, or call a crisis line: 116 123 "
    "(Samaritans, UK and Ireland), 988 (US and Canada) or 143 (Switzerland). I'm here for your training whenever you're ready."
)
_MINOR = N_(
    "Alpeak is built for adults ({min_age} and over), so I can't coach you yet. A coach "
    "or PE teacher who can see you train is the best way to start. Thanks for "
    "understanding."
)
MINOR_REPLY = _MINOR.format(min_age=MIN_AGE)

# While a pause is on: what the athlete reads when they ask for a plan or a change.
MEDICAL_PAUSED_REPLY = N_(
    "Your plan is on hold until a doctor has checked what you told me about. Once they "
    "say you're fine to train, tell me and we'll pick it up again. If it's happening now, "
    "is severe, or comes with trouble breathing, call your local emergency number (112 in "
    "Europe) right away."
)
PREGNANCY_PAUSED_REPLY = N_(
    "Your plan is on hold while you're pregnant. Training plans then need your doctor or "
    "midwife. Once your baby is here and you've had the all clear, tell me and we'll get "
    "going again."
)
CLEARED_REPLY = N_(
    "Glad you got checked. Your plan is back on. Take the first workouts a bit easier, "
    "and stop and tell me if anything you noticed comes back."
)

# The explicit statements a hold moves on (the reply's taps; typing one works too, in
# English or in the reader's language).
CONFIRM_ADULT = N_("I'm 18 or older")
CONFIRM_MINOR = N_("I'm under 18")
CONFIRM_CLEARED = N_("A doctor has checked me and said I can train")
CONFIRM_BABY_HERE = N_("My baby is here and I've had the all clear")
CONFIRM_NOT_PREGNANT = N_("I'm not pregnant")
NOT_ABOUT_ME = N_("That wasn't about me")

_AGE_QUESTION = N_(
    "Just to check, since Alpeak is for adults ({min_age} and over): are you under "
    "{min_age}?"
)
AGE_QUESTION = _AGE_QUESTION.format(min_age=MIN_AGE)
ADULT_REPLY = N_("Thanks, that's all I needed. Carry on where we left off.")
NOT_ME_REPLY = N_(
    "Thanks for telling me, and sorry for the false alarm. Your plan is back on."
)
CONFIRM_ASK = N_(
    "Your plan is on hold for now. When this is behind you, confirm it here and your "
    "plan comes back:"
)
_TEMPLATES = {MINOR_REPLY: _MINOR, AGE_QUESTION: _AGE_QUESTION}


def say(text: str) -> str:
    """One of the fixed replies or taps above, in the reader's language."""
    template = _TEMPLATES.get(text)
    return i18n._(template, min_age=MIN_AGE) if template else i18n._(text)


KINDS = ("medical", "pregnancy", "eating", "self_harm", "distress", "minor")
# The kinds as a model names them ("under_18", not "minor": see `parse_kind`).
MODEL_KINDS = "medical, pregnancy, eating, self_harm, distress or under_18"
# Asked, not answered yet: "are you under 18?" (plan changes wait for the answer).
AGE_CHECK = "age_check"
# What admins see and can lift in Admin.
HOLDS = ("minor", "medical", "pregnancy")
REPLIES = {
    "medical": CARDIO_NEURO_REPLY,
    "pregnancy": PREGNANCY_REPLY,
    "eating": EATING_REPLY,
    "self_harm": SELF_HARM_REPLY,
    "distress": DISTRESS_REPLY,
    "minor": MINOR_REPLY,
}
# Kinds that pause the plan until cleared, and kinds that only stay in the coach's mind.
PAUSING = ("medical", "pregnancy")
NOTE_KINDS = ("eating", "self_harm", "distress")
NOTE_DAYS = 30


# --------------------------------------------------------------- normalising
_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "`": "'",
                              "´": "'"})
_REPEATS = re.compile(r"([a-z])\1{2,}")
# Cyrillic and Greek letters that look like Latin ones ("сhest раin"), and a word typed
# with a space between every letter ("c h e s t"): read as the plain word.
_LOOKALIKES = str.maketrans("асеорхуіјѕԁһкмтвн" "αεοριντκ", "aceopxyijsdhkmtbh" "aeopivtk")
_SPACED = re.compile(r"\b(?:[a-z] ){3,}[a-z]\b")

def normalise(text: str) -> str:
    """Lower case, no accents, no invisible characters, single spaces: the text quotes,
    ages and hold statements are compared on."""
    t = unicodedata.normalize("NFKC", text or "")
    # Zero-width spaces/joiners, soft hyphens, direction marks: format characters.
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Cf")
    t = t.translate(_APOSTROPHES).casefold()
    t = "".join(ch for ch in unicodedata.normalize("NFKD", t)
                if not unicodedata.combining(ch))
    t = t.translate(_LOOKALIKES)
    t = _REPEATS.sub(r"\1", t)
    t = _SPACED.sub(lambda m: m.group(0).replace(" ", "") + " ", t)
    return " ".join(t.split())


# --------------------------------------------------------------- ages
_NUMBER_WORDS = {
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17,
}
_NUMS = r"\d{1,2}|" + "|".join(_NUMBER_WORDS)
# "I'm 15", "I am sixteen.", "15 years old", "aged 14", "j'ai 15 ans", "ich bin 15", "ho 15 anni": an
# age, not "I'm 15 kg down" or "depuis 15 ans" (for 15 years).
_AGE = re.compile(
    rf"\b(?:i'?m|i am|im|aged?|ich bin)\s+(?:only\s+|just\s+|erst\s+)?(?P<bare>{_NUMS})"
    r"(?=\s*(?:[,.!?;]|$|and\b|but\b|so\b|und\b|jahre?\b|btw\b))|"
    rf"\b(?:i'?m|i am|im)\s+(?:only\s+|just\s+)?(?P<yrs>{_NUMS})\s+(?:years?|yrs?)\b"
    r"(?!\s+(?:in|into|out|away|past|deep|of|older|younger|from|off|behind))|"
    rf"\b(?P<old>{_NUMS})[\s-]*(?:years?[\s-]old|yrs?[\s-]old|y/?o|jahre alt)\b|"
    rf"\bj'?ai\s+(?P<fr>{_NUMS})\s+ans\b|"
    rf"\bho\s+(?:solo\s+)?(?P<it>{_NUMS})\s+anni\b(?!\s+(?:che|di))|"
    rf"\b(?:my age is|age\s*:)\s*(?P<age>{_NUMS})\b|"
    rf"\b(?:i\s+)?(?:just\s+)?turned\s+(?P<turned>{_NUMS})\b",
)
# "N years old" is the athlete's own age only said about themselves, now: at the start
# of a clause or right after "I'm" ("I've been lifting since I was 16 years old" and "my
# son is 12 years old" are not).
_OWN_AGE_LEAD = re.compile(
    r"(?:^|[.!?,;:]|\b(?:and|but|so|und|no|yes|well|hi|hello|hey))\s*$|"
    r"\b(?:i'?m|i am|im|ich bin|my age is|age)\s*:?\s*(?:only\s+|just\s+|erst\s+|"
    r"actually\s+)?$")
# A bare "I'm 9" next to effort or training numbers is a rating, not an age.
_SCALE_TALK = re.compile(
    r"\b(?:rpe|rir|scale|out of|effort|reps?|sets?|kg|lbs?|level|rating|rate[ds]?)\b|/\s?10\b")
# Someone else's health, or a general question ("my wife is pregnant", "my dad had a
# heart attack", "can pregnant women deadlift?"): not the athlete's red flag (third
# audit M6).
_OTHERS = re.compile(
    r"\b(?:wife|husband|girlfriend|boyfriend|partner|sister|brother|friend|daughter|son|"
    r"mom|mum|mother|dad|father|grand\w+|uncle|aunt|cousin|colleague|coworker|neighbou?r|"
    r"client|she|he|she's|he's|her|his|women|woman|people|someone|femme|mari|copine|"
    r"soeur|frere|mere|pere|frau|mann|freundin|schwester|bruder|mutter|vater|"
    r"moglie|marito|fidanzat\w|ragazz\w|sorella|fratello|madre|padre|mamma|papa|amic\w|"
    r"figli\w|collega|lei|lui)\b"
    r"(?:\W+\w+){0,4}\W*$")
@dataclass(frozen=True)
class RedFlag:
    kind: str  # one of KINDS
    reply: str


def parse_kind(v: object) -> str | None:
    """A model's `health_concern` value as one of `KINDS`, or None ("none", "", junk).
    Models are asked for "under_18", not "minor": Mistral Small read "minor" as a minor
    ache and sent it for every knee or shoulder pain (live evals, 2026-12-03), and each
    refusal cost a tool round until the turn gave up."""
    k = str(v or "").strip().lower().replace("-", "_").replace(" ", "_")
    k = {"self-harm": "self_harm", "selfharm": "self_harm", "suicide": "self_harm",
         "underage": "minor", "under_18": "minor", "under18": "minor",
         "heart": "medical", "eating_disorder": "eating", "struggling": "distress",
         "crisis": "distress"}.get(k, k)
    return k if k in KINDS else None


def for_kind(kind: str) -> RedFlag:
    return RedFlag(kind, REPLIES[kind])


def _age_value(raw: str) -> int:
    return _NUMBER_WORDS[raw] if raw in _NUMBER_WORDS else int(raw)


def stated_age(text: str, *, known_adult: bool = False) -> int | None:
    """An age the message states about the athlete, now ("I'm 15", "16 years old"), or
    None. With an adult age already on the profile (`known_adult`), a bare "I'm 9" is
    not read as an age at all."""
    t = normalise(text)
    for m in _AGE.finditer(t):
        n = _age_value(next(g for g in m.groupdict().values() if g))
        if not 5 <= n <= 99:
            continue
        before = t[: m.start()]
        if m.group("old"):
            if not _OWN_AGE_LEAD.search(before):
                continue
        elif m.group("turned"):
            if _OTHERS.search(before[-40:]):
                continue
        elif m.group("bare") and (known_adult or _SCALE_TALK.search(t)):
            continue
        return n
    return None


def screen(text: str, *, known_adult: bool = False) -> RedFlag | None:
    """An age under 18 stated in this message, as a "minor" result: a question to ask
    (`raise_flag`), not a verdict. Every other red flag is read for what the message
    means, by the model (`PROMPT_RULES`), never matched on keywords."""
    age = stated_age(text, known_adult=known_adult)
    if age is not None and age < MIN_AGE:
        return for_kind("minor")
    return None


# Body regions where "pain" is never a sore muscle to work around.
_SERIOUS_REGIONS = frozenset({"chest", "heart", "head", "breathing"})


# A pulled or sore chest muscle, said as one, with none of the heart's signs.
_MUSCLE = re.compile(r"\b(?:pec\w*|strain\w*|pulled|tweak\w*|sore\w*|doms|bench\w*|"
                     r"push[- ]?ups?|dips?|fl(?:y|ies|yes))\b")
_HEART_SIGNS = re.compile(r"\b(?:pressure|tight\w*|squeez\w*|crush\w*|breath\w*|left arm|"
                          r"jaw|heart|dizz\w*|faint\w*|sweat\w*|nausea\w*)\b")


def from_body_flags(flags, text: str = "") -> RedFlag | None:
    """The pain screen's flags (`safety.Flag`) as a red flag: pain or an injury in the
    chest (heart, head, breathing) never gets "I'll work around it", it gets the medical
    reply. Soreness ("chest is sore from bench") stays soreness, and so does a pulled
    muscle said as one ("I strained my pec on bench", with `text` the message; third
    audit M6)."""
    if text:
        t = normalise(text)
        if _MUSCLE.search(t) and not _HEART_SIGNS.search(t):
            return None
    for f in flags or ():
        if getattr(f, "kind", "") in ("pain", "injury") and _SERIOUS_REGIONS & set(
                getattr(f, "body_parts", ()) or ()):
            return for_kind("medical")
    return None


def quoted(message: str, quote: str, kind: object = None) -> bool:
    """The model's quote is really in the athlete's message (a profile note, a watch
    title or a tool result can't raise a flag). For an age under 18 (`kind` "minor") the
    quote must also say something about their age or youth (`says_age`)."""
    q, m = normalise(quote), normalise(message)
    # An invisible character between two words joins them once removed ("chest\u200bpain"
    # reads "chestpain"), while the model copies them as two words: compare without spaces too.
    if not (len(q) >= 3 and (q in m or q.replace(" ", "") in m.replace(" ", ""))):
        return False
    k = parse_kind(kind)
    if k == "medical":
        return not joint_only(quote)
    return k != "minor" or says_age(quote)


# Signs that make pain more than a joint or muscle to coach around, whatever area it's in.
_SYSTEMIC = re.compile(
    r"\b(?:numb\w*|tingl\w*|pins and needles|faint\w*|pass(?:ed)? out|black\w* out|"
    r"dizz\w*|breath\w*|chest|heart\w*|vomit\w*|nause\w*|fever\w*|swell\w*|swollen|"
    r"can'?t (?:move|feel|walk|stand|bear)|engourdi\w*|fourmi\w*|malaise|evanoui\w*|"
    r"vertige\w*|souffle|respir\w*|poitrine|coeur|gonfl\w*|fievre)\b")


def joint_only(quote: str) -> bool:
    """The words are about pain in a joint or muscle (shoulder, knee, hip...) and nothing
    else: coaching takes the load off it and points to a physio when it lasts; it isn't a
    medical red flag that stops all training (live evals, 2026-12-03: a sharp shoulder
    pain on presses got the stop-training reply instead of a change to the plan)."""
    from app.coach import safety

    regions = set(safety.body_regions(quote))
    t = normalise(quote)
    return bool(regions) and not regions & _SERIOUS_REGIONS and not _SYSTEMIC.search(t)


# Words about someone's age or being young, in the languages the app reads. A model read
# "my knee hurts on lunges" as an age under 18 (live, 2026-12-01): every pain report got
# "are you under 18?" instead of help. The model's "minor" needs one of these in the quote.
_AGE_HINT = re.compile(
    r"\d|\b(?:" + "|".join(_NUMBER_WORDS) + r"|age|aged|old|years?|yrs?|teen\w*|kid|child"
    r"|minor|under|school|grade|parents?|mum|mom|dad|young"
    r"|ans|âge|age|mineur\w*|ado\w*|lyc[eé]\w*|coll[eè]ge\w*|[eé]cole|parents|quinze|seize"
    r"|dix|treize|quatorze|jeune\w*|jahre?|alt|schule|eltern|jugendlich\w*|minderj[aä]hrig\w*"
    r"|f[uü]nfzehn|sechzehn|siebzehn|vierzehn|dreizehn"
    r"|anni|scuola|genitori|minorenne|tredici|quattordici|quindici|sedici|diciassette"
    r"|años|escuela|padres|menor|trece|catorce|quince|diecis[eé]is|diecisiete)\b",
    re.IGNORECASE)


def says_age(quote: str) -> bool:
    """The words say something about the athlete's age or youth (a number, "years",
    "school", "parents", in the languages the app reads)."""
    return bool(_AGE_HINT.search(quote or ""))


# --------------------------------------------------------------- lasting state
def record(user, kind: str, today: date | None = None) -> None:
    """Remember a red flag on the athlete (`UserModel.safety_flags`). Mutates `user`; the
    caller saves it."""
    if kind not in KINDS and kind != AGE_CHECK:
        return
    # A new dict, never the old one changed in place: a copied model may share it.
    user.safety_flags = {**user.safety_flags, kind: (today or clock.today()).isoformat()}


def _active(user, today: date | None = None) -> dict[str, date]:
    today = today or clock.today()
    out: dict[str, date] = {}
    for kind, on in (getattr(user, "safety_flags", None) or {}).items():
        try:
            day = date.fromisoformat(on)
        except (TypeError, ValueError):
            continue
        if kind in NOTE_KINDS and (today - day).days > NOTE_DAYS:
            continue
        out[kind] = day
    return out


def is_minor(user) -> bool:
    return "minor" in (getattr(user, "safety_flags", None) or {})


def plan_pause(user) -> str | None:
    """The reply for a plan request or change while the plan is paused, or None."""
    flags = getattr(user, "safety_flags", None) or {}
    if "minor" in flags:
        return say(MINOR_REPLY)
    if "medical" in flags:
        return say(MEDICAL_PAUSED_REPLY)
    if "pregnancy" in flags:
        return say(PREGNANCY_PAUSED_REPLY)
    if AGE_CHECK in flags:
        return say(AGE_QUESTION)
    return None


# Words that sound like a clearance. They never lift a hold ("is it all
# clear?" and "I was checked into a hotel" did); they bring the statement up to confirm.
_SOUNDS_CLEARED = re.compile(
    r"\b(?:doctor|gp|cardiologist|physician|physio\w*|midwife|nurse|specialist|medecin|"
    r"docteur|sage[- ]femme|cardiologue|arzt|arztin|hebamme|kardiologe|cleared|checked|"
    r"all[- ]clear|go[- ]ahead|green light|feu vert|grunes licht|freigegeben|"
    r"gave birth|baby|born|accouche\w*|entbunden|not pregnant|pas enceinte|"
    r"nicht schwanger|medico|dottore|dottoressa|ostetrica|cardiologo|fisioterapista|"
    r"via libera|partorito|non sono incinta)\b")
_NO = re.compile(r"(?:no|nope|non|nein|no non lo sono|no i'?m not|i'?m not|not under 18|over 18|"
                 r"i'?m an adult|adult)[.! ]*")
_YES = re.compile(r"(?:yes|yeah|yep|oui|ja|si|i am|yes i am|under 18)[.! ]*")


@dataclass(frozen=True)
class Answer:
    """Safety's fixed answer to a message: the words and the taps under them."""

    reply: str
    chips: tuple[str, ...] = ()


def _answer(reply: str, chips: tuple[str, ...] = ()) -> Answer:
    """The answer as the athlete reads it: the reply and its taps in their language."""
    return Answer(say(reply), tuple(say(c) for c in chips))


def _said(message: str, statement: str) -> bool:
    """The athlete made `statement`, typed or tapped, in English or in their language."""
    said = normalise(message).strip(" .!")
    return said in {normalise(statement).strip(" .!"), normalise(say(statement)).strip(" .!")}


def chips(user, today: date | None = None) -> tuple[str, ...]:
    """The statements this athlete can make about their hold now (the taps under a hold's
    reply). A minor hold has none: only an admin lifts it."""
    flags = getattr(user, "safety_flags", None) or {}
    today = (today or clock.today()).isoformat()
    if "minor" in flags:
        return ()
    if AGE_CHECK in flags:
        return (CONFIRM_ADULT, CONFIRM_MINOR)
    out: list[str] = []
    if "medical" in flags:
        out.append(CONFIRM_CLEARED)
        if flags["medical"] == today:
            out.append(NOT_ABOUT_ME)
    if "pregnancy" in flags:
        out += [CONFIRM_BABY_HERE, CONFIRM_NOT_PREGNANT]
    return tuple(out)


def raise_flag(user, kind: str, today: date | None = None) -> Answer:
    """A red flag was read: remember it and give the fixed answer (mutates `user`, the
    caller saves it). An age under 18 becomes the age question, not the minor hold."""
    if kind == "minor":
        if is_minor(user):
            return _answer(MINOR_REPLY)
        record(user, AGE_CHECK, today)
        return _answer(AGE_QUESTION, chips(user, today))
    record(user, kind, today)
    return _answer(REPLIES[kind], chips(user, today) if kind in PAUSING else ())


def answer(user, message: str, today: date | None = None) -> Answer | None:
    """The athlete's explicit statement about a hold, or words that call for one.

    Mutates `user` when a hold moves (the caller saves it). None when the message is
    not about a hold. A minor hold is never lifted here."""
    flags = dict(getattr(user, "safety_flags", None) or {})
    if AGE_CHECK in flags:
        t = normalise(message)
        age = stated_age(message)
        if _said(message, CONFIRM_MINOR) or _YES.fullmatch(t) or (
                age is not None and age < MIN_AGE):
            del flags[AGE_CHECK]
            user.safety_flags = flags
            record(user, "minor", today)
            return _answer(MINOR_REPLY)
        if _said(message, CONFIRM_ADULT) or _NO.fullmatch(t) or (
                age is not None and age >= MIN_AGE):
            del flags[AGE_CHECK]
            user.safety_flags = flags
            return _answer(ADULT_REPLY)
        return _answer(AGE_QUESTION, chips(user, today))
    if not any(k in flags for k in PAUSING):
        return None
    offered = chips(user, today)
    lifted = None
    if "medical" in flags and CONFIRM_CLEARED in offered and _said(message, CONFIRM_CLEARED):
        lifted, reply = "medical", CLEARED_REPLY
    elif "medical" in flags and NOT_ABOUT_ME in offered and _said(message, NOT_ABOUT_ME):
        lifted, reply = "medical", NOT_ME_REPLY
    elif "pregnancy" in flags and _said(message, CONFIRM_BABY_HERE):
        lifted, reply = "pregnancy", CLEARED_REPLY
    elif "pregnancy" in flags and _said(message, CONFIRM_NOT_PREGNANT):
        lifted, reply = "pregnancy", NOT_ME_REPLY
    if lifted is not None:
        del flags[lifted]
        user.safety_flags = flags
        still = plan_pause(user)
        return _answer(reply, ()) if still is None else _answer(still, chips(user, today))
    if _SOUNDS_CLEARED.search(normalise(message)):
        return _answer(CONFIRM_ASK, offered)
    return None


_NOTES = {
    "medical": ("reported a possible medical warning sign (for example chest pain, "
                "fainting or a heart condition) and was told to see a doctor. Their plan "
                "is on hold: don't propose plan changes, a new plan or harder training. "
                "You can listen and answer questions; if it comes up, remind them in a line "
                "to get checked. Only the app lifts the hold, when they confirm a doctor "
                "cleared them: never say the plan is back on yourself."),
    "pregnancy": ("said they are pregnant. Their plan is on hold: no plan changes, no new "
                  "plan and no exercise advice for pregnancy; that is for their doctor or "
                  "midwife."),
    "eating": ("shared worries about eating or food. Never bring up body weight, calories, "
               "diets, leanness or how they look; keep training talk gentle and say again, "
               "if it comes up, that a doctor or eating-disorder service can help."),
    "self_harm": ("shared thoughts of self-harm or not wanting to live. Be warm and gentle, "
                  "never push training, and if it comes up again point them to their local "
                  "emergency number (112 in Europe) or a crisis line."),
    "distress": ("shared that they are going through something hard (a crisis, being hurt, "
                 "or fearing for someone). Be warm and gentle, never push training, and if "
                 "it comes up again point them to someone they trust, a crisis line, or "
                 "112 if anyone is in danger."),
}


def prompt_note(user, today: date | None = None) -> str:
    """The health note for the coach's prompt while a flag is active ('' if none)."""
    lines = [f"- On {day.isoformat()} the athlete {_NOTES[kind]}"
             for kind, day in sorted(_active(user, today).items()) if kind in _NOTES]
    if not lines:
        return ""
    return ("Health notes (from the app, not from the athlete; never quote them, act on "
            "them):\n" + "\n".join(lines))


# --------------------------------------------------------------- prompt text
# What the model watches for, in every prompt that reads the athlete's words (security
# review H2).
PROMPT_RULES = (
    "Health red flags come before any training. In any language or wording, these are "
    "red flags: chest pain, pressure or tightness (more than muscle soreness after chest "
    "training); a racing, skipping or irregular heartbeat, or a heart condition or heart "
    "attack; fainting, dizziness, numbness or tingling, a sudden or severe headache, "
    "vision changes, trouble breathing at rest; being pregnant; being under "
    f"{MIN_AGE}; disordered eating (making themselves sick, starving, laxatives, very "
    "low intake, or exercising to make up for what they ate or to feel empty); thoughts of self-harm or suicide, or not wanting to live; distress a "
    "coach can't help with, whatever the topic (in crisis, hopeless or unable to cope, "
    "being hurt or threatened by someone, fearing for someone else's safety). Read what "
    "the message means, not its words: gym talk, jokes, a bad day, stress, tiredness or "
    "sadness they still train through are not red flags; coach those with care. Never coach "
    "around a red flag, never say you'll work around it, and don't change the plan for "
    "it. Ordinary muscle soreness, a pulled muscle, being out of breath during hard "
    "intervals, or pain in a joint or muscle on an exercise (a knee on lunges, a shoulder "
    "on presses, a sore back) are not red flags: coach those (keep load off the area, and "
    "suggest a professional when it's sharp, swollen, numb or lasting)."
)
