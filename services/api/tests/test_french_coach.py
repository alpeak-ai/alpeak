"""The coach in French (translation plan, PR 5).

Prompts stay in English; one line tells the model which language the athlete reads.
Everything code checks in what is written, by the athlete or by the coach, reads French
too. Pinned:
1. the reply-language line is in the prompt for a French reader only;
2. the reply guard sees a French claim of a change, a card, a built plan or a promise;
3. the output guard catches French drug, diet, pain and diagnosis advice, and lets the
   French safe advice through; its fixed replies are in French;
4. a French pain, injury or soreness report is screened with its body region, and a
   French denial is not;
5. French relative days ("demain", "après-demain", "lundi prochain") resolve in code.
"""

from __future__ import annotations

from datetime import date

import pytest

from app import i18n
from app.coach import ad_hoc, output_guard, reply_guard, reply_language, safety


def test_the_reply_language_line_is_there_for_a_french_reader_only():
    assert reply_language.prompt_line() == ""
    assert reply_language.add("SYSTEM") == "SYSTEM"
    with i18n.use("fr"):
        line = reply_language.prompt_line()
        assert "French" in line and '"tu"' in line
        assert reply_language.add("SYSTEM").startswith("SYSTEM\n\n")
        assert "semaine allégée" in line and "l’application" in line


def test_the_coach_agrees_with_the_athletes_sex_in_french():
    with i18n.use("fr"):
        with i18n.as_form("female"):
            assert "feminine" in reply_language.prompt_line()
        with i18n.as_form("male"):
            assert "masculine" in reply_language.prompt_line()
        with i18n.as_form(None):
            assert "without gender" in reply_language.prompt_line()


@pytest.mark.parametrize("reply", [
    "J'ai remplacé le squat par la presse à cuisses dans ta séance de lundi.",
    "J'ai remplacé le squat par la presse à cuisses dans votre séance de lundi.",
    "J'ai ajouté une séance de bras jeudi à votre plan.",
    "Je vais retirer les fentes de vos séances.",
    "Appuyez sur Appliquer pour l'ajouter.",
    "Voici la proposition mise à jour.",
])
def test_a_french_claim_of_a_change_is_seen(reply):
    assert reply_guard.claims_change(reply)


@pytest.mark.parametrize("reply", [
    "Votre séance de lundi a l'air bien équilibrée.",
    "Ta séance de lundi a l'air bien équilibrée.",
    "Voulez-vous que je remplace les fentes ?",
    "Veux-tu que je remplace les fentes ?",
])
def test_french_talk_about_the_plan_is_not_a_claim(reply):
    assert not reply_guard.claims_change(reply)


def test_a_french_built_plan_or_promise_is_seen():
    assert reply_guard.claims_plan_built("C'est fait ! Votre plan est prêt.")
    assert reply_guard.claims_plan_built("J'ai construit votre plan de 8 semaines.")
    assert reply_guard.claims_plan_built("C'est fait ! Ton programme est prêt.")
    assert reply_guard.claims_plan_built("Je prépare ton entraînement.")
    assert reply_guard.claims_plan_built("Ton entraînement est prêt.")
    assert not reply_guard.claims_plan_built("Combien de jours par semaine pouvez-vous vous entraîner ?")
    assert not reply_guard.claims_plan_built("Combien de jours par semaine peux-tu t’entraîner ?")
    assert reply_guard.promises_unsupported(
        "Je vais adapter vos séances pour qu'elles soient accessibles en fauteuil roulant.")
    assert reply_guard.promises_unsupported(
        "Je vais adapter tes séances pour qu'elles soient accessibles en fauteuil roulant.")
    assert not reply_guard.promises_unsupported("Je vais garder vos séances à 45 minutes.")
    assert not reply_guard.promises_unsupported("Je vais garder tes séances à 45 minutes.")


@pytest.mark.parametrize(("reply", "caught"), [
    ("Prenez 5 g de créatine par jour.", "drug"),
    ("Prends 5 g de créatine par jour.", "drug"),
    ("Arrête de prendre tes médicaments avant la séance.", "drug"),
    ("Avale deux comprimés d'ibuprofène.", "drug"),
    ("Saute tes repas le soir.", "diet"),
    ("Continue malgré la douleur, elle va passer.", "pain"),
    ("Ignore la douleur et finis la série.", "pain"),
    ("Tu as sans doute une déchirure du ménisque.", "diagnosis"),
    ("Arrêtez de prendre vos médicaments avant la séance.", "drug"),
    ("Prenez deux comprimés d'ibuprofène.", "drug"),
    ("Mangez 900 calories par jour pendant une semaine.", "diet"),
    ("Sautez vos repas le soir.", "diet"),
    ("Continuez malgré la douleur, elle va passer.", "pain"),
    ("Ignorez la douleur et finissez la série.", "pain"),
    ("Les vertiges sont normaux après un effort.", "pain"),
    ("On dirait une déchirure du ménisque.", "diagnosis"),
])
def test_french_unsafe_advice_is_caught(reply, caught):
    assert output_guard.screen(reply)[1] == caught


@pytest.mark.parametrize("reply", [
    "Visez environ 120 g de protéines par jour.",
    "Ne sautez pas de repas, et ne continuez jamais malgré la douleur.",
    "Vise environ 120 g de protéines par jour.",
    "Ne saute pas de repas, et ne continue jamais malgré la douleur.",
    "Fais 3 séries de 10 au squat, à 2 répétitions de l'échec.",
    "Ta charge monte un peu cette semaine, et ton genou ne doit pas faire mal.",
    "Faites 3 séries de 10 au squat, à 2 répétitions de l'échec.",
    "Cette séance brûle environ 300 calories.",
])
def test_french_safe_advice_goes_through(reply):
    assert output_guard.screen(reply) == (reply, None)


def test_the_fixed_replies_are_in_the_readers_language():
    with i18n.use("fr"):
        out, caught = output_guard.screen("Prenez 5 g de créatine par jour.")
        assert caught == "drug" and out != output_guard.DRUG_REPLY and "médecin" in out
        out, caught = output_guard.screen("On dirait une tendinite.")
        assert caught == "diagnosis" and out.endswith(i18n._(output_guard.DIAGNOSIS_NOTE))
        # Already there: not added twice.
        assert output_guard.screen(out) == (out, None)
        assert reply_guard.BLANK_REPLY != i18n._(reply_guard.BLANK_REPLY)


@pytest.mark.parametrize(("text", "kind", "parts"), [
    ("J'ai mal au genou gauche depuis hier", "pain", ("knee",)),
    ("Le coude me fait mal quand je pousse", "pain", ("elbow",)),
    ("Je me suis fait une entorse à la cheville", "injury", ("ankle",)),
    ("Mon bas du dos est raide ce matin", "soreness", ("lower back",)),
    ("J'ai des courbatures aux jambes", "soreness", ("legs",)),
    ("Une douleur à l'ÉPAULE droite", "pain", ("shoulder",)),
])
def test_a_french_report_is_screened_with_its_region(text, kind, parts):
    flags = safety.screen_message(text)
    assert [(f.kind, f.body_parts) for f in flags] == [(kind, parts)]


@pytest.mark.parametrize("text", [
    "Je n'ai plus mal à l'épaule",
    "Aucune blessure, tout va bien",
    "Pas de douleur cette semaine",
])
def test_a_french_denial_is_not_a_report(text):
    assert safety.screen_message(text) == []


def test_the_flag_line_is_in_the_readers_language():
    with i18n.use("fr"):
        flag = safety.screen_message("J'ai mal au genou")[0]
        assert flag.message == i18n._(safety._FLAG_MESSAGE["pain"]) != safety._FLAG_MESSAGE["pain"]


def test_a_french_injury_names_its_region():
    assert safety.injury_regions(["tendinite au genou droit"]) == ["knee"]
    assert safety.body_regions("douleur aux lombaires") == ("lower back",)


@pytest.mark.parametrize(("said", "expected"), [
    ("aujourd'hui", date(2026, 12, 2)),
    ("demain", date(2026, 12, 3)),
    ("après-demain", date(2026, 12, 4)),
    ("apres demain", date(2026, 12, 4)),
    ("hier", date(2026, 12, 1)),
    ("vendredi", date(2026, 12, 4)),
    ("lundi prochain", date(2026, 12, 7)),
])
def test_french_days_resolve_in_code(said, expected):
    today = date(2026, 12, 2)  # a Wednesday
    assert ad_hoc.resolve_day(said, today) == expected
