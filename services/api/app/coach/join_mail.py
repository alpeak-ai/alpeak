"""The joining emails (app.coach.access): "welcome", "you're in" and "you're invited".

* **Welcome**: someone signed up and got in straight away (open sign-ups). Sent once, on
  their first sign-in, in the language they signed up in.
* **You're in**: a waiting account was let in (by an admin, or by the daily upkeep once
  there is room). Without it a person who signed up and was told to wait would never
  know to come back. In their language when the app knows it.
* **You're invited**: an admin invited an address from the landing page's waiting list.
  It has no account yet, so no known language: the email carries English, then French.

Both are the first thing a new member sees from Alpeak, so they read like a welcome, not
a notice: why they signed up, what is waiting for them, one clear button. Each goes as
HTML (a picture of the coach changing a week, made for these emails, served by the web
app under /email/) with a plain-text version for clients that show text only. No
tracking pixels or tracked links (app.mail).

Each can end with a short personal note from whoever runs the server, set on the Admin
page (`JoinConfig.welcome_note`); none when it is empty.

Best-effort: email off (SMTP_HOST unset) or a failed send never stops letting someone in.
"""

from __future__ import annotations

import logging
import math
import threading
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from html import escape

from app import mail
from app.config import Settings
from app.i18n import _, current, ngettext, use
from app.models import MailKind

logger = logging.getLogger("alpeak.join_mail")

# Snowfield (docs/brand.md), written out: mail clients ignore CSS variables.
ACCENT = "#0e5e74"
INK = "#13232b"
MUTED = "#5b6b75"
PAGE = "#f2f6f8"
SOFT = "#e4f1f3"
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
HERO_LANGS = ("en", "fr", "de", "it")  # apps/web/public/email/hero-<lang>.jpg


def _base(settings: Settings) -> str:
    return settings.public_url.rstrip("/")


def _app_url(settings: Settings) -> str:
    return _base(settings) + "/"


def _email_of(repo, user_id: str) -> str | None:
    for a in repo.accounts_for_user(user_id):
        if a.deleted_at is None and a.email:
            return a.email
    return None


@dataclass
class Content:
    """One email's words in one language; `html()` and `text()` lay them out."""

    preheader: str
    heading: str
    lead: str
    button: str
    hero_alt: str
    points_title: str
    points: list[tuple[str, str]]
    note: str
    footer: str
    lang: str = "en"
    extra: list[str] = field(default_factory=list)
    # The personal note (paragraphs split on blank lines) and the name it is signed with.
    personal: str = ""
    signed: str = ""


def with_note(c: Content, repo) -> Content:
    """`c` with the Admin page's personal note in its language, if there is one."""
    from app.coach import access

    cfg = access.join_config(repo)
    words = cfg.welcome_note.get(c.lang, "").strip()
    if words:
        c.personal, c.signed = words, cfg.welcome_note_by.strip()
    return c


def _points() -> list[tuple[str, str]]:
    return [
        (_("A plan that fits you"),
         _("Tell your coach your goal, the days you have and your equipment. Your first "
           "plan is ready in a few minutes.")),
        (_("It changes when life does"),
         _("Busy week, a trip, sore legs? Say it in one sentence and your coach reworks "
           "the days ahead.")),
        (_("Built on training research"),
         _("Every workout follows what research shows works for someone like you, and you "
           "can always see why.")),
        (_("It gets better as you train"),
         _("Log your workouts and the next ones adjust. The longer you train, the better "
           "it fits.")),
    ]


def _free_line(days: int) -> str:
    return ngettext("Your first day is free. No card needed.",
                    "Your first {n} days are free. No card needed.", days)


def _hero_alt() -> str:
    return _("A chat with the coach: a work trip turns Wednesday into a 25-minute "
             "workout in the hotel room.")


def new_year_monday(today: date) -> date | None:
    """In December, the first Monday of January: the day many people want to start, and
    one the app offers at setup (apps/web SetupFlow). None the rest of the year."""
    if today.month != 12:
        return None
    jan1 = date(today.year + 1, 1, 1)
    return jan1 + timedelta(days=(7 - jan1.weekday()) % 7)


# The New Year offer's last day to join (app.billing.new_year.LAST_JOIN_DAY): from
# December to then, the joining emails say what it gives.
OFFER_FROM = date(2026, 12, 1)
OFFER_LAST_DAY = date(2027, 1, 31)


def _season(lead: str, today: date | None, invite: bool = False) -> str:
    """The lead, with "pick the day you start" in December (setup asks for it), and the
    New Year offer while it runs."""
    today = today or date.today()
    out = lead
    monday = new_year_monday(today)
    if monday is not None:
        out += " " + _("Pick the day you want to start: Monday {day} January works.",
                       day=monday.day)
    if OFFER_FROM <= today <= OFFER_LAST_DAY:
        out += " " + (_("New Year offer: CHF 5 a month for your first 3 months, if you sign "
                        "up by 31 January.")
                      if invite else
                      _("New Year offer: CHF 5 a month for your first 3 months."))
    return out


def welcome_content(free_days: int | None, today: date | None = None) -> Content:
    """In the current language. `free_days`: days left on their free trial, if any."""
    return Content(
        lang=current(),
        preheader=_("Your coach is ready. Your first plan takes a few minutes."),
        heading=_("You're in. Let's build your plan."),
        lead=_season(_("You signed up for a coach that fits training around your life, not "
                       "the other way around. Your spot is open now."), today),
        button=_("Build my first plan"),
        hero_alt=_hero_alt(),
        points_title=_("What's waiting for you"),
        points=_points(),
        note=_free_line(free_days) if free_days else "",
        footer=_("You're getting this email because you signed up for Alpeak."),
    )


def open_welcome_content(free_days: int | None, today: date | None = None) -> Content:
    """Open sign-ups: they got in on their own, straight away (no waiting, no spot)."""
    today = today or date.today()
    lead = _("Your coach plans your training around your weeks, and changes it whenever "
             "life gets in the way.")
    if OFFER_FROM <= today <= OFFER_LAST_DAY:
        lead += " " + _("New Year offer: CHF 5 a month for your first 3 months.")
    return Content(
        lang=current(),
        preheader=_("Your coach is ready whenever you are."),
        heading=_("Welcome to Alpeak!"),
        lead=lead,
        button=_("Open Alpeak"),
        hero_alt=_hero_alt(),
        points_title=_("What's waiting for you"),
        points=_points(),
        note=_free_line(free_days) if free_days else "",
        footer=_("You're getting this email because you signed up for Alpeak."),
    )


def invite_content(trial_days: int, today: date | None = None) -> Content:
    return Content(
        lang=current(),
        preheader=_("Alpeak is open. Your spot is saved for this email address."),
        heading=_("Your spot is ready."),
        lead=_season(_("You asked to hear when Alpeak opens. It's open: sign up with this "
                       "email address and your coach builds your first plan with you."), today,
                     invite=True),
        button=_("Claim my spot"),
        hero_alt=_hero_alt(),
        points_title=_("What's waiting for you"),
        points=_points(),
        note=_free_line(trial_days),
        footer=_("You're getting this email because you joined the Alpeak waiting list."),
    )


# ------------------------------------------------------------------------------- layout


def text(c: Content, url: str) -> str:
    # No "label: value" lines: French puts a space before the colon, English doesn't.
    parts = [c.heading, c.lead, f"{c.button}\n{url}", c.points_title + "\n\n"
             + "\n\n".join(f"{t}\n{d}" for t, d in c.points)]
    if c.note:
        parts.append(c.note)
    if c.personal:
        parts.append(c.personal + (f"\n\n{c.signed}" if c.signed else ""))
    parts.append(c.footer)
    return "\n\n".join(parts)


def _block(c: Content, url: str, hero: str | None) -> str:
    """One language's content as email-safe table rows (inline styles only)."""
    e = escape
    rows = [
        (f'<tr><td class="px" style="padding:8px 32px 0;font:700 28px/1.2 {FONT};color:{INK};'
         f'letter-spacing:-0.01em">{e(c.heading)}</td></tr>'),
        (f'<tr><td class="px" style="padding:14px 32px 0;font:400 17px/1.55 {FONT};color:{INK}">'
         f'{e(c.lead)}</td></tr>'),
        _button(c.button, url, top=24),
    ]
    if hero:
        rows.append(
            f'<tr><td class="hero" style="padding:28px 24px 0"><a href="{e(url)}" style="text-decoration:none">'
            f'<img src="{e(hero)}" width="552" alt="{e(c.hero_alt)}" style="display:block;'
            f'width:100%;max-width:552px;height:auto;border:0;border-radius:16px;'
            f'font:400 14px/1.4 {FONT};color:{MUTED}"></a></td></tr>')
    rows.append(f'<tr><td class="px" style="padding:32px 32px 4px;font:700 13px/1.2 {FONT};color:{ACCENT};'
                f'letter-spacing:0.08em;text-transform:uppercase">{e(c.points_title)}</td></tr>')
    for i, (title, desc) in enumerate(c.points, 1):
        rows.append(
            f'<tr><td class="px" style="padding:14px 32px 0"><table role="presentation" cellpadding="0" '
            f'cellspacing="0" border="0" width="100%"><tr>'
            f'<td width="40" valign="top" style="padding-top:2px"><div style="width:28px;height:28px;'
            f'border-radius:14px;background:{SOFT};color:{ACCENT};font:700 14px/28px {FONT};'
            f'text-align:center">{i}</div></td>'
            f'<td valign="top" style="font:400 15px/1.5 {FONT};color:{MUTED}">'
            f'<div style="font:600 16px/1.4 {FONT};color:{INK}">{e(title)}</div>{e(desc)}</td>'
            f'</tr></table></td></tr>')
    if c.note:
        rows.append(
            f'<tr><td class="px" style="padding:28px 32px 0"><div style="background:{SOFT};border-radius:12px;'
            f'padding:14px 18px;font:600 15px/1.45 {FONT};color:{ACCENT}">{e(c.note)}</div></td></tr>')
    rows.append(_button(c.button, url, top=24))
    if c.personal:
        paras = [p.strip() for p in c.personal.replace("\r", "").split("\n\n") if p.strip()]
        body = "".join(
            f'<p style="margin:0 0 12px;font:400 16px/1.6 {FONT};color:{INK}">'
            f'{e(p).replace(chr(10), "<br>")}</p>' for p in paras)
        if c.signed:
            body += (f'<p style="margin:4px 0 0;font:600 16px/1.4 {FONT};color:{INK}">'
                     f'{e(c.signed)}</p>')
        rows.append(
            f'<tr><td class="px" style="padding:36px 32px 0"><div style="border-top:1px solid '
            f'#dde6ea;padding-top:24px">{body}</div></td></tr>')
    return "\n".join(rows)


def _below(lang: str) -> str:
    """"<this language> version further down", written in that language (the French
    catalog says "Version française plus bas")."""
    with use(lang):
        return _("English version further down")


def _button(label: str, url: str, top: int) -> str:
    e = escape
    return (f'<tr><td class="px" style="padding:{top}px 32px 0"><table role="presentation" cellpadding="0" '
            f'cellspacing="0" border="0"><tr><td style="border-radius:12px;background:{ACCENT}">'
            f'<a href="{e(url)}" style="display:inline-block;padding:15px 28px;font:700 16px/1 {FONT};'
            f'color:#ffffff;text-decoration:none;border-radius:12px">{e(label)}</a>'
            f'</td></tr></table></td></tr>')


def html(settings: Settings, parts: list[Content], url: str) -> str:
    """The whole email: logo, each language's block (the first with the picture), footer."""
    e = escape
    base = _base(settings)
    first = parts[0]
    blocks = []
    for i, c in enumerate(parts):
        hero = f"{base}/email/hero-{c.lang}.jpg" if i == 0 and c.lang in HERO_LANGS else None
        if i:
            blocks.append('<tr><td style="padding:40px 32px 8px"><div style="border-top:1px solid '
                          '#dde6ea"></div></td></tr>')
        blocks.append(_block(c, url, hero))
    footer = " ".join(e(c.footer) for c in parts)
    # A second language further down: say so at the top, in that language.
    more = "".join(
        f'<tr><td class="px" style="padding:4px 32px 0;font:400 13px/1.4 {FONT};color:{MUTED}">'
        f'{e(_below(c.lang))}</td></tr>' for c in parts[1:])
    return f"""<!doctype html>
<html lang="{e(first.lang)}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light">
<style>@media (max-width:480px){{.px{{padding-left:20px!important;padding-right:20px!important}}.hero{{padding-left:12px!important;padding-right:12px!important}}}}</style>
<title>{e(first.heading)}</title></head>
<body style="margin:0;padding:0;background:{PAGE}">
<div style="display:none;max-height:0;overflow:hidden;opacity:0">{e(first.preheader)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{PAGE}">
<tr><td align="center" style="padding:24px 8px">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:600px;background:#ffffff;border-radius:20px">
<tr><td class="px" style="padding:28px 32px 8px"><a href="{e(url)}" style="text-decoration:none">
<img src="{e(base)}/icon-192.png" width="36" height="36" alt="" style="display:inline-block;vertical-align:middle;border:0;border-radius:9px">
<span style="display:inline-block;vertical-align:middle;margin-left:10px;font:700 20px/1 {FONT};color:{INK}">Alpeak</span></a></td></tr>
{more}
{"".join(blocks)}
<tr><td class="px" style="padding:36px 32px 32px;font:400 13px/1.5 {FONT};color:{MUTED}">{footer}<br>
<a href="{e(url)}" style="color:{MUTED}">{e(url.removeprefix("https://").rstrip("/"))}</a></td></tr>
</table></td></tr></table></body></html>"""


# ------------------------------------------------------------------------------ sending


def _free_days(repo, user_id: str, now: datetime) -> int | None:
    from app.models import Tier

    m = repo.get_membership(user_id)
    if m is None or m.tier is not Tier.trial or m.trial_ends_at is None:
        return None
    ends = m.trial_ends_at if m.trial_ends_at.tzinfo else m.trial_ends_at.replace(tzinfo=UTC)
    days = math.ceil((ends - now).total_seconds() / 86_400)  # just let in: 30, not 29
    return days if days > 0 else None


def welcome(settings: Settings, repo, user_id: str,
            now: datetime | None = None) -> tuple[str, str, str]:
    """(subject, text, html) for someone just let in, in their language."""
    now = now or datetime.now(UTC)
    url = _app_url(settings)
    with use(repo.get_user_model(user_id).locale):
        c = with_note(welcome_content(_free_days(repo, user_id, now), now.date()), repo)
        subject = _("You're in: your coach is ready")
    return subject, text(c, url), html(settings, [c], url)


def open_welcome(settings: Settings, repo, user_id: str,
                 now: datetime | None = None) -> tuple[str, str, str]:
    """(subject, text, html) for someone who just signed up and got straight in."""
    now = now or datetime.now(UTC)
    url = _app_url(settings)
    with use(repo.get_user_model(user_id).locale):
        c = with_note(open_welcome_content(_free_days(repo, user_id, now), now.date()), repo)
        subject = _("Welcome to Alpeak")
    return subject, text(c, url), html(settings, [c], url)


def send_welcome(settings: Settings, repo, user_id: str) -> bool:
    """Tell someone just let in. True when the email went out."""
    if not mail.enabled(settings):
        return False
    to = _email_of(repo, user_id)
    if to is None:
        return False
    subject, body, page = welcome(settings, repo, user_id)
    try:
        mail.send(settings, to, subject, body, page, kind=MailKind.youre_in, repo=repo)
    except mail.MailError as exc:
        logger.warning("the you're-in email could not be sent: %s", exc)
        return False
    return True


def invite(settings: Settings, trial_days: int, repo=None) -> tuple[str, str, str]:
    """(subject, text, html): English first, then French (no known language)."""
    url = _app_url(settings)
    parts = []
    subjects = []
    for lang in ("en", "fr"):
        with use(lang):
            c = invite_content(trial_days)
            parts.append(with_note(c, repo) if repo is not None else c)
            subjects.append(_("Your spot at Alpeak is ready"))
    body = "\n\n---\n\n".join(text(c, url) for c in parts)
    return " / ".join(subjects), body, html(settings, parts, url)


def send_invite(settings: Settings, to: str, trial_days: int, repo) -> bool:
    """Invite a waiting-list address. True when the email went out."""
    if not mail.enabled(settings):
        return False
    subject, body, page = invite(settings, trial_days, repo)
    try:
        mail.send(settings, to, subject, body, page, kind=MailKind.invite,
                  repo=repo)
    except mail.MailError as exc:
        logger.warning("an invitation email could not be sent: %s", exc)
        return False
    return True


def send_open_welcome(settings: Settings, repo, user_id: str) -> bool:
    """Welcome someone who just signed up and got straight in. True when it went out."""
    if not mail.enabled(settings):
        return False
    to = _email_of(repo, user_id)
    if to is None:
        return False
    subject, body, page = open_welcome(settings, repo, user_id)
    try:
        mail.send(settings, to, subject, body, page, kind=MailKind.welcome, repo=repo)
    except mail.MailError as exc:
        logger.warning("the welcome email could not be sent: %s", exc)
        return False
    return True


def send_open_welcome_soon(settings: Settings, repo, user_id: str) -> None:
    """The same, off the sign-in request: the mail server never slows down someone's
    first sign-in."""
    if not mail.enabled(settings):
        return

    def run() -> None:
        try:
            send_open_welcome(settings, repo, user_id)
        except Exception:
            logger.exception("the welcome email failed")

    threading.Thread(target=run, name="welcome-mail", daemon=True).start()
