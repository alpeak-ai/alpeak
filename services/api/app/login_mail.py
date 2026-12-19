"""The sign-in code email (app.own_login): Alpeak's look, the reader's language, the
code in the subject too so it can be read from the notification."""

from __future__ import annotations

from html import escape

from app import mail
from app.coach.join_mail import ACCENT, FONT, INK, MUTED, PAGE, SOFT
from app.config import Settings
from app.i18n import _, current
from app.models import MailKind


def content(code: str) -> tuple[str, str, str]:
    """(subject, heading, small print) in the current language."""
    return (
        _("{code} is your Alpeak code", code=code),
        _("Here's your code"),
        _("Didn't ask for it? You can ignore this email."),
    )


def render(settings: Settings, code: str) -> tuple[str, str, str]:
    """(subject, text, html)."""
    subject, heading, small = content(code)
    base = settings.public_url.rstrip("/")
    e = escape
    text = f"{heading}\n\n{code}\n\n{small}\n"
    page = f"""<!doctype html>
<html lang="{e(current())}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light">
<title>{e(subject)}</title></head>
<body style="margin:0;padding:0;background:{PAGE}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{PAGE}">
<tr><td align="center" style="padding:24px 8px">
<table role="presentation" width="480" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:480px;background:#ffffff;border-radius:20px">
<tr><td style="padding:28px 32px 8px">
<img src="{e(base)}/icon-192.png" width="36" height="36" alt="" style="display:inline-block;vertical-align:middle;border:0;border-radius:9px">
<span style="display:inline-block;vertical-align:middle;margin-left:10px;font:700 20px/1 {FONT};color:{INK}">Alpeak</span></td></tr>
<tr><td style="padding:16px 32px 0;font:700 24px/1.25 {FONT};color:{INK}">{e(heading)}</td></tr>
<tr><td style="padding:20px 32px 0"><div style="background:{SOFT};border-radius:14px;padding:18px 0;text-align:center;font:700 34px/1 {FONT};letter-spacing:0.3em;padding-left:0.3em;color:{ACCENT};-webkit-user-select:all;user-select:all">{e(code)}</div></td></tr>
<tr><td style="padding:20px 32px 32px;font:400 14px/1.5 {FONT};color:{MUTED}">{e(small)}</td></tr>
</table></td></tr></table></body></html>"""
    return subject, text, page


def send(settings: Settings, to: str, code: str, repo) -> None:
    """Raises mail.MailError when it can't go out. Recorded on the account the address
    belongs to, when there is one already (app.mail)."""
    subject, text, page = render(settings, code)
    mail.send(settings, to, subject, text, page, kind=MailKind.sign_in_code, repo=repo)
