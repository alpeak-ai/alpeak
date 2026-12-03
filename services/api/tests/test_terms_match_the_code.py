"""The terms page (apps/web/public/terms.html) promises what the code does.

Each number a person reads in the terms is the one the code runs on, so changing a rule
without changing the terms (or the other way round) fails here.
"""

from __future__ import annotations

from pathlib import Path

from app import billing
from app.coach import consent, goodbye, use_clock
from app.config import Settings

ROOT = Path(__file__).resolve().parents[3]
TERMS = (ROOT / "apps/web/public/terms.html").read_text()
PRIVACY = (ROOT / "apps/web/public/privacypolicy.html").read_text()


def test_the_trial_length_is_the_default_one():
    assert Settings().trial_days == 30
    assert "30 days of Coach for free" in TERMS and "We don't ask for a card" in TERMS


def test_a_month_unused_pauses_the_membership():
    assert use_clock.IDLE_DAYS == 30
    assert "If you don't use Alpeak for a month, your membership pauses" in TERMS
    # What counts as using it is the same list everywhere.
    for page in (TERMS, PRIVACY):
        assert "opening the app, logging a workout or talking to" in page


def test_one_month_is_thirty_days_and_never_renews():
    assert billing.PASS_DAYS == 30
    assert "Pay once for 30 days of Coach. It never renews." in TERMS


def test_three_months_away_with_a_weeks_notice():
    assert goodbye.DELETE_DAYS == 90 and goodbye.NOTICE_DAYS == 7
    assert goodbye.DELETE_DAYS - goodbye.REMIND_DAYS == goodbye.NOTICE_DAYS
    for page in (TERMS, PRIVACY):
        assert "If you don't use Alpeak for three months, we delete your account" in page
    assert "A week before, we email you" in TERMS


def test_the_terms_and_the_privacy_policy_link_each_other():
    assert 'href="/privacypolicy.html"' in TERMS and 'href="/terms.html"' in PRIVACY
    assert f"Version {consent.CURRENT_VERSION}." in PRIVACY


def test_the_seller_is_named_where_people_pay():
    assert "Paddle.com sells Alpeak memberships on our behalf" in TERMS
    assert "Paddle.com sells the membership on our behalf" in PRIVACY
    membership = (ROOT / "apps/web/src/components/Membership.tsx").read_text()
    assert 'href="/terms.html"' in membership
