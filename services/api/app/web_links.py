"""Links the app shows the athlete (citations, the "Why?" menu's sources).

A source link is rendered as a clickable `<a href>` in the browser, so anything that is not
a plain web address (`javascript:`, `data:`, `file:` ...) must never reach it: such a link
would run in the app's page when tapped. The web app checks again before rendering
(apps/web/src/lib/links.ts); this keeps unsafe links out of what the API stores and returns.
"""

from __future__ import annotations

from urllib.parse import urlsplit


def is_web_url(value: str) -> bool:
    """True for an absolute http(s) address with a host, nothing else."""
    if not value or value != value.strip() or any(ch < " " for ch in value):
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return parts.scheme.lower() in {"http", "https"} and bool(parts.hostname)


def web_url_or_none(value: object) -> object:
    """Pydantic `before` validator body: drop a link that is not a web address."""
    if isinstance(value, str) and not is_web_url(value):
        return None
    return value
