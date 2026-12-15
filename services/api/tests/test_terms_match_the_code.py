"""The terms page (apps/web/public/terms.html) promises what the code does.

Each number a person reads in the terms is the one the code runs on, so changing a rule
without changing the terms (or the other way round) fails here.
"""

from __future__ import annotations

from pathlib import Path

from app import billing
from app.coach import consent
from app.config import Settings

ROOT = Path(__file__).resolve().parents[3]
TERMS = (ROOT / "apps/web/public/terms.html").read_text()
PRIVACY = (ROOT / "apps/web/public/privacypolicy.html").read_text()
REFUNDS = (ROOT / "apps/web/public/refunds.html").read_text()
REFUNDS_FR = (ROOT / "apps/web/public/fr/refunds.html").read_text()
REFUNDS_DE = (ROOT / "apps/web/public/de/refunds.html").read_text()
REFUNDS_IT = (ROOT / "apps/web/public/it/refunds.html").read_text()


def test_the_trial_length_is_the_default_one():
    assert Settings().trial_days == 30
    assert "30-day free trial" in TERMS and "We don't ask for a card" in TERMS


def test_the_offers_on_sale_are_the_ones_the_terms_describe():
    assert billing.KINDS == ("monthly", "months_3", "months_6", "months_12")
    assert billing.OFFERS == {"months_3": 3, "months_6": 6, "months_12": 12}
    assert "Pay once for 3, 6 or 12 months" in TERMS and "It never renews" in TERMS
    assert "It renews every month until you cancel" in TERMS


def test_nobody_is_deleted_for_being_away():
    for page in (TERMS, PRIVACY):
        assert "three months" not in page
    assert "Your account stays until you delete it" in TERMS
    assert "Until you delete your account" in PRIVACY


def test_the_terms_and_the_privacy_policy_link_each_other():
    assert 'href="/privacypolicy.html"' in TERMS and 'href="/terms.html"' in PRIVACY
    assert f"Version {consent.CURRENT_VERSION}." in PRIVACY


def test_the_seller_is_named_where_people_pay():
    assert "Link, Stripe's payment service, sells Alpeak memberships on our behalf" in TERMS
    assert "Link, Stripe's payment service, sells the membership on our behalf" in PRIVACY
    assert "Paddle" not in TERMS + PRIVACY + REFUNDS + REFUNDS_FR + REFUNDS_DE + REFUNDS_IT
    membership = (ROOT / "apps/web/src/components/Membership.tsx").read_text()
    assert 'href="/terms.html"' in membership


def test_the_stores_are_named_for_what_is_bought_in_the_phone_app():
    from app.billing import revenuecat

    assert set(revenuecat.STORE_NAMES.values()) == {"app_store", "play_store"}
    assert "Apple (App Store) or Google (Google Play) sell the membership instead" in TERMS
    assert "only the App Store or Google Play can cancel it" in TERMS
    assert "RevenueCat checks the purchase with them" in PRIVACY
    membership = (ROOT / "apps/web/src/components/Membership.tsx").read_text()
    assert 'href="/privacypolicy.html"' in membership and "Restore your membership" in membership


def test_the_refund_policy_says_what_the_terms_say():
    # A window of 14 days or more, no conditions (what payment providers review).
    assert "within 14 days of any payment" in TERMS and "no questions asked" in TERMS
    assert "within 14 days of any payment" in REFUNDS and "No questions asked" in REFUNDS
    assert "14 jours" in REFUNDS_FR and "Sans justification" in REFUNDS_FR
    assert "14 Tagen" in REFUNDS_DE and "Ohne Begründung" in REFUNDS_DE
    assert "14 giorni" in REFUNDS_IT and "Senza domande" in REFUNDS_IT
    for page in (TERMS, REFUNDS, REFUNDS_FR, REFUNDS_DE, REFUNDS_IT):
        assert "don't refund" not in page and "non-refundable" not in page
    assert 'href="/refunds.html"' in TERMS and 'href="/terms.html"' in REFUNDS
    assert "info@alpeak.ai" in REFUNDS and "info@alpeak.ai" in REFUNDS_FR and "info@alpeak.ai" in REFUNDS_IT
    assert "info@alpeak.ai" in REFUNDS_DE


TERMS_DE = (ROOT / "apps/web/public/de/terms.html").read_text()
PRIVACY_DE = (ROOT / "apps/web/public/de/privacypolicy.html").read_text()


def test_the_german_terms_and_privacy_policy_keep_the_english_facts():
    """The German pages are translations: same versions, same numbers, English prevails."""
    terms_version = TERMS.split("Version ")[1].split(".")[0:2]
    assert "Version " + ".".join(terms_version) + "." in TERMS_DE
    assert f"Version {consent.CURRENT_VERSION}." in PRIVACY_DE
    for page in (TERMS_DE, PRIVACY_DE):
        assert "gilt die englische" in page and "Paddle" not in page
    assert "30 Tagen kostenlos" in TERMS_DE and "ohne Kreditkarte" in TERMS_DE
    assert "14 Tagen nach einer Zahlung" in TERMS_DE and "3, 6 oder 12 Monate" in TERMS_DE
    assert "mindestens 30 Tage" in TERMS_DE and "ab 18 Jahren" in TERMS_DE
    assert "Bis du dein Konto löschst" in PRIVACY_DE and "90 Tage" in PRIVACY_DE
    assert "bis zu 30 Tage" in PRIVACY_DE and "bis zu sechs Monate" in PRIVACY_DE
    assert 'href="/de/privacypolicy.html"' in TERMS_DE and 'href="/de/terms.html"' in PRIVACY_DE
