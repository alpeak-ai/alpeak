"""The privacy notice shows the version people actually agree to.

The in-app notice (Consent.tsx), the public policy page and the server's consent record
(app.coach.consent.CURRENT_VERSION) must name the same version.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.coach import consent

ROOT = Path(__file__).resolve().parents[3]


def test_the_notice_and_the_policy_page_show_the_version_people_agree_to():
    app_notice = (ROOT / "apps/web/src/components/Consent.tsx").read_text()
    shown = re.search(r"export const PRIVACY = .*?version: '([^']+)'", app_notice, re.DOTALL)
    assert shown and shown.group(1) == consent.CURRENT_VERSION
    page = (ROOT / "apps/web/public/privacypolicy.html").read_text()
    assert f"Version {consent.CURRENT_VERSION}." in page
