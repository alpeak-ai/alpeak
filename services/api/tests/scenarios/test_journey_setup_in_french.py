"""Journey — "I set up in French" (translation plan, French next steps).

Someone reading the app in French goes through the setup card, the recap and the
plan-built message, all through the real API, with no model. Pinned:
1. the setup questions and their choices are in French; the values code reads are not;
2. the recap card is in French, and the stored recap still starts with the marker the
   web looks for;
3. the plan-built message is in French and starts with the translated "Your plan is
   ready" the web looks for; a typed tap through the questions answers in French too.
"""

from __future__ import annotations

from .harness import Scenario
from .test_journey_setup_form import ANSWERS


def _french(s: Scenario) -> Scenario:
    s.client.headers["Accept-Language"] = "fr"
    return s


def test_the_setup_card_recap_and_plan_message_are_in_french(scenario):
    s = _french(scenario("home_light_kit"))
    form = {q["step"]: q for q in s.onboarding()["form"]}
    assert form["goal"]["text"] == "Qu’attendez-vous de l’entraînement en ce moment ?"
    labels = {c["value"]: c["label"] for c in form["goal"]["choices"]}
    assert labels["build_muscle"] == "Prendre du muscle" and labels["get_back"] == "Retrouver la forme"
    days = [c["label"] for c in form["training_days"]["choices"]]
    assert days[:2] == ["lun.", "mar."] and days[-1] == "N’importe quels jours"
    assert form["kit"]["choices"][0]["value"] == "full_gym"

    r = s.client.post("/chat", json={
        "message": "Voici mes réponses",
        "onboarding": {"kind": "form", "answers": ANSWERS, "dumbbell_max_kg": 3,
                       "hold": True},  # held (their words follow), to read the recap
    })
    assert r.status_code == 200, r.text
    body = r.json()
    recap = body["recap"]
    assert recap["title"] == "Votre programme" and recap["build_label"] == "Construire mon programme"
    items = {i["step"]: (i["label"], i["value"]) for i in recap["items"]}
    assert items["equipment"] == ("Matériel", "Élastiques et haltères jusqu’à 3 kg")
    assert items["sex"] == ("Sexe", "Je préfère ne pas le dire")
    assert items["days_per_week"][1] == "2 par semaine (lun. et jeu.)"
    stored = [m["content"] for m in s.coach_messages() if m["role"] == "assistant"]
    assert "**Your plan**" in stored[-1]

    built = s.build_from_recap()
    assert built["reply"].startswith("Votre programme est prêt : ")
    assert "Première séance" in built["reply"]


def test_tapping_through_the_questions_answers_in_french(scenario):
    s = _french(scenario("steady_intermediate"))
    q = s.onboarding()["question"]
    assert q["step"] == "goal" and q["text"].startswith("Qu’attendez-vous")
    body = s.tap("goal", "build_muscle")
    assert body["reply"].startswith("Prendre du muscle, c’est noté.")
    assert body["question"]["text"] == "Avez-vous déjà fait de la musculation ?"
