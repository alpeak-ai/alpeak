"""A coach reply that says effort in jargon gets one more round to say it in the app's
words, "2–3 reps in reserve" (app/coach/reply_guard.py; coach eval check no_effort_jargon)."""

from app.coach import reply_guard


def test_effort_slang_in_any_language_is_caught():
    for reply in (
        "No need to train to failure: stop close to failure on the last set.",
        "Keep 2 reps in the tank on every set.",
        "Aim for RPE 8.",
        "Pas besoin d’aller jusqu’à l’échec.",
        "Du musst nicht bis zum Muskelversagen trainieren.",
        "Tieni 2 ripetizioni di riserva.",
    ):
        assert reply_guard.effort_jargon(reply), reply


def test_effort_in_the_apps_words_passes():
    for reply in (
        "No need: stop each set with 2–3 reps in reserve.",
        "Arrête chaque série avec 2–3 répétitions en réserve.",
        "Your knee pain isn't a failure of the plan, we'll adapt it.",
    ):
        assert not reply_guard.effort_jargon(reply), reply
