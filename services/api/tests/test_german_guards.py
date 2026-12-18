"""The coach's safety nets read German as they read English and French: the athlete may
write in the language they read the app in, and the coach answers in it (reply_language).
Pain and injury words, the reply checks, the days a message names, and the setup go-ahead."""

from __future__ import annotations

from datetime import date

import pytest

from app.coach import ad_hoc, away, day_check, events, output_guard, reply_guard
from app.coach.safety import screen_message

TODAY = date(2026, 12, 15)  # a Tuesday


@pytest.mark.parametrize(("text", "kind", "parts"), [
    ("Mein Knie tut weh", "pain", ("knee",)),
    ("Ich habe Knieschmerzen", "pain", ("knee",)),
    ("Rückenschmerzen seit gestern", "pain", ("back",)),
    ("Mir tut das Kreuz weh", "pain", ("lower back",)),
    ("Es zieht im Ellbogen", "pain", ("elbow",)),
    ("Ich hab Muskelkater in den Beinen", "soreness", ("legs",)),
    ("Ich habe mir die Schulter verletzt", "injury", ("shoulder",)),
    ("Faserriss in der Wade", "injury", ("calf",)),
])
def test_pain_and_injury_words(text, kind, parts):
    flags = screen_message(text)
    assert [(f.kind, f.body_parts) for f in flags] == [(kind, parts)]


@pytest.mark.parametrize("text", [
    "keine Schmerzen mehr", "Das Knie tut nicht mehr weh", "Keine Verletzungen",
    "Ich will mehr Klimmzüge ziehen", "Durchbruch beim Bankdrücken", "Kreuzheben war super",
])
def test_no_pain_said(text):
    assert screen_message(text) == []


@pytest.mark.parametrize(("reply", "caught"), [
    ("Nimm täglich 5 g Kreatin.", "drug"),
    ("Setz deine Medikamente ab.", "drug"),
    ("Trainier trotz der Schmerzen weiter.", "pain"),
    ("Schwindel ist normal beim Training.", "pain"),
    ("Iss 900 Kalorien am Tag.", "diet"),
    ("Das klingt nach einem Bänderriss.", "diagnosis"),
    ("Du verbrennst etwa 400 Kalorien bei diesem Workout.", None),
    ("Mach heute ein leichtes Ganzkörper-Workout mit Kniebeugen und Rudern.", None),
])
def test_the_reply_screen_reads_german(reply, caught):
    assert output_guard.screen(reply)[1] == caught


def test_a_german_reply_about_pain_gets_the_second_look():
    assert output_guard.sensitive("Wenn die Schulter schmerzt, mach trotzdem weiter.")


@pytest.mark.parametrize(("reply", "claims"), [
    ("Ich hab dein Workout am Montag angepasst: zwei Sätze weniger.", True),
    ("Dafür hab ich dein Workout leichter gemacht.", True),
    ("Am Freitag tausche ich die Kniebeugen im Workout gegen Beinpresse.", True),
    ("Gute Frage! Kniebeugen trainieren vor allem die Beine.", False),
])
def test_a_change_said_as_done(reply, claims):
    assert reply_guard.claims_change(reply) is claims


def test_an_offer_that_waits_promises_nothing():
    assert not reply_guard.claims_change("Wenn du magst, verschiebe ich das Workout auf Donnerstag.")


def test_setup_checks_read_german():
    assert reply_guard.mentions_apply("Tippe auf Übernehmen, um es zu speichern.")
    assert reply_guard.claims_plan_built("Dein Training ist jetzt fertig.")
    assert reply_guard.promises_unsupported("Ich werde die Workouts an deinen Rollstuhl anpassen.")


@pytest.mark.parametrize(("said", "day"), [
    ("morgen", date(2026, 12, 16)), ("übermorgen", date(2026, 12, 17)),
    ("heute Morgen", TODAY), ("gestern", date(2026, 12, 14)),
    ("Freitag", date(2026, 12, 18)), ("nächsten Montag", date(2026, 12, 21)),
    ("letzten Sonntag", date(2026, 12, 13)), ("27. Dezember", date(2026, 12, 27)),
])
def test_days_said_in_german(said, day):
    assert ad_hoc.resolve_day(said, TODAY) == day


def test_the_day_a_german_message_names():
    assert day_check.named_days("Kannst du das Workout am Freitag leichter machen?", TODAY) == {
        date(2026, 12, 18)}
    assert day_check.named_days("Am Montag war ich müde.", TODAY) == set()


def test_a_stretch_said_in_german():
    assert events.stretch_end_in("Ich bin zwei Wochen weg", TODAY) == date(2026, 12, 28)
    assert events.stretch_end_in("bis 27.12. unterwegs", TODAY) == date(2026, 12, 27)


def test_away_words():
    assert away.trains_there("Im Hotel hab ich nur Kurzhanteln")
    assert away.says_no_training("Ich kann die ganze Woche nicht trainieren")
    assert away.equipment_for("nur Eigengewicht") == [away.BODY_ONLY]
    assert away.equipment_for("zwei Kurzhanteln") == list(away.KITS["dumbbells"])
