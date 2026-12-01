"""GET /goodbye/keep — "keep my data", the link in the three-month reminder email
(app.coach.goodbye). No sign-in: the link is signed with the server's key and names the
reminder it came from. Answers a short page in the person's language. Opening it twice, or
an email scanner opening it first, is harmless: the worst it does is keep the data.
"""

from __future__ import annotations

from html import escape

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from app.coach import goodbye
from app.container import get_container
from app.i18n import _, use

router = APIRouter()


def _page(title: str, text: str) -> HTMLResponse:
    html = (
        '<!doctype html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(title)}</title></head>"
        f"<body><h1>{escape(title)}</h1><p>{escape(text)}</p></body></html>"
    )
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


@router.get("/goodbye/keep", response_class=HTMLResponse, include_in_schema=False)
def keep_my_data(u: str = "", s: int = 0, t: str = "") -> HTMLResponse:
    c = get_container()
    locale = c.repo.get_user_model(u).locale if u else None
    with use(locale):
        if goodbye.keep(c.repo, c.settings, u, s, t):
            return _page(_("Your data stays"),
                         _("We won't delete your account. If you're away another three "
                           "months, we'll ask again first."))
        return _page(_("This link doesn't work anymore"),
                     _("Open the app to keep your account: any visit keeps it."))
