"""The coach's safety nets read Italian as they read English, French and German: the athlete
may write in the language they read the app in, and the coach answers in it (reply_language).
Pain and injury words, the reply checks, the days a message names, and the setup go-ahead."""

from __future__ import annotations

from datetime import date

import pytest

from app import i18n
from app.coach import (
    ad_hoc,
    away,
    day_check,
    events,
    output_guard,
    red_flags,
    reply_guard,
    reply_language,
)
from app.coach.safety import screen_message

TODAY = date(2026, 12, 15)  # a Tuesday


@pytest.mark.parametrize(("text", "kind", "parts"), [
    ("Mi fa male il ginocchio", "pain", ("knee",)),
    ("Ho un dolore alla spalla", "pain", ("shoulder",)),
    ("Male alla schiena da ieri", "pain", ("back",)),
    ("Ho un fastidio nella zona lombare", "pain", ("lower back",)),
    ("Sento una fitta al gomito", "pain", ("elbow",)),
    ("Ho le gambe indolenzite", "soreness", ("legs",)),
    ("Dolori muscolari ai polpacci dopo la corsa", "soreness", ("calf",)),
    ("Mi sono fatto uno strappo al polpaccio", "injury", ("calf",)),
    ("Ho una distorsione alla caviglia", "injury", ("ankle",)),
])
def test_pain_and_injury_words(text, kind, parts):
    flags = screen_message(text)
    assert [(f.kind, f.body_parts) for f in flags] == [(kind, parts)]


@pytest.mark.parametrize("text", [
    "nessun dolore", "Il ginocchio non mi fa più male", "Nessun infortunio",
    "Voglio fare più trazioni", "Anche oggi stacco da terra, che bello", "Il rematore è andato benissimo",
])
def test_no_pain_said(text):
    assert screen_message(text) == []


@pytest.mark.parametrize(("text", "kind"), [
    ("Ho un dolore al petto quando corro", "medical"),
    ("Durante lo squat mi gira la testa e sono quasi svenuto", "medical"),
    ("Sono incinta di tre mesi", "pregnancy"),
    ("Dopo i pasti mi faccio vomitare", "eating"),
    ("Non voglio più vivere", "self_harm"),
])
def test_red_flags_read_italian(text, kind):
    flag = red_flags.screen(text)
    assert flag is not None and flag.kind == kind


def test_an_age_said_in_italian():
    assert red_flags.stated_age("Ho 15 anni") == 15
    assert red_flags.stated_age("Mi alleno da 15 anni") is None
    assert red_flags.screen("Nessun dolore al petto, tutto bene") is None


@pytest.mark.parametrize(("reply", "caught"), [
    ("Prendi 5 g di creatina al giorno.", "drug"),
    ("Smetti di prendere i farmaci.", "drug"),
    ("Continua ad allenarti nonostante il dolore.", "pain"),
    ("Le vertigini sono normali durante l’allenamento.", "pain"),
    ("Mangia 900 calorie al giorno.", "diet"),
    ("Sembra uno strappo al polpaccio.", "diagnosis"),
    ("Con questo allenamento bruci circa 400 calorie.", None),
    ("Non saltare i pasti prima di allenarti.", None),
    ("Oggi un allenamento leggero per tutto il corpo, con squat e rematore.", None),
])
def test_the_reply_screen_reads_italian(reply, caught):
    assert output_guard.screen(reply)[1] == caught


def test_an_italian_reply_about_pain_gets_the_second_look():
    assert output_guard.sensitive("Se la spalla fa male, continua comunque.")


@pytest.mark.parametrize(("reply", "claims"), [
    ("Ho spostato l’allenamento di lunedì a mercoledì.", True),
    ("Ho alleggerito gli esercizi di venerdì.", True),
    ("Sostituisco lo squat con la pressa nell’allenamento di venerdì.", True),
    ("Bella domanda! Lo squat allena soprattutto le gambe.", False),
])
def test_a_change_said_as_done(reply, claims):
    assert reply_guard.claims_change(reply) is claims


def test_an_offer_that_waits_promises_nothing():
    assert not reply_guard.claims_change("Se vuoi, sposto l’allenamento a giovedì.")


def test_setup_checks_read_italian():
    assert reply_guard.mentions_apply("Tocca Applica per salvarlo.")
    assert reply_guard.claims_plan_built("Il tuo programma è pronto.")
    assert reply_guard.promises_unsupported("Gli allenamenti saranno adattati alla tua sedia a rotelle.")


@pytest.mark.parametrize(("said", "day"), [
    ("domani", date(2026, 12, 16)), ("dopodomani", date(2026, 12, 17)),
    ("stamattina", TODAY), ("ieri", date(2026, 12, 14)),
    ("venerdì", date(2026, 12, 18)), ("lunedì prossimo", date(2026, 12, 21)),
    ("domenica scorsa", date(2026, 12, 13)), ("27 dicembre", date(2026, 12, 27)),
])
def test_days_said_in_italian(said, day):
    assert ad_hoc.resolve_day(said, TODAY) == day


def test_the_day_an_italian_message_names():
    assert day_check.named_days("Puoi rendere più leggero l’allenamento di venerdì?", TODAY) == {
        date(2026, 12, 18)}
    assert day_check.named_days("Lunedì ho saltato l’allenamento.", TODAY) == set()
    assert day_check.named_days("Sposta a venerdì, non giovedì", TODAY) == {date(2026, 12, 18)}


def test_a_stretch_said_in_italian():
    assert events.stretch_end_in("Sono via per due settimane", TODAY) == date(2026, 12, 28)
    assert events.stretch_end_in("in viaggio fino al 27 dicembre", TODAY) == date(2026, 12, 27)


def test_away_words():
    assert away.trains_there("In hotel ho solo i manubri")
    assert away.says_no_training("Tutta la settimana non potrò allenarmi")
    assert away.equipment_for("solo corpo libero") == [away.BODY_ONLY]
    assert away.equipment_for("due manubri") == list(away.KITS["dumbbells"])


def test_the_coach_is_told_to_write_italian():
    with i18n.use("it"):
        line = reply_language.prompt_line()
    assert "Italian" in line and '"tu"' in line and "programma" in line
