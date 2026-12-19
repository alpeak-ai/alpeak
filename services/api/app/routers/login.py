"""Alpeak's own sign-in screen (app.own_login): public routes the web app's
`/auth/login` page calls while it finishes a sign-in ZITADEL handed it.

* GET  /auth/login/{request}        — what the screen needs (suggested address, a
  provider the app asked for); 404 `expired` when ZITADEL no longer knows the request.
* POST /auth/login/{request}/code   — send a code to an address; returns a state to
  send back with the code.
* POST /auth/login/{request}/verify — the code: returns the app's callback URL.
* POST /auth/login/{request}/idp    — start Google (or Apple): where to send the browser.
* POST /auth/login/{request}/idp/done — back from the provider: the app's callback URL.

Errors are 4xx/5xx with `detail` = `expired` | `failed` | `wrong_code` | `too_many` | `refused` |
`unavailable` (and `left`, tries left, for a wrong code). Nothing here calls a model.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import mail, own_login
from app.config import get_settings
from app.entitlements import Entitlement as E
from app.entitlements import free
from app.routers.waitlist import client_address, valid_email

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.account)])

STATUS = {"expired": 410, "failed": 502, "wrong_code": 400, "too_many": 429, "refused": 403,
          "unavailable": 503}


def _err(exc: own_login.LoginError) -> JSONResponse:
    body: dict = {"detail": exc.kind}
    if exc.left is not None:
        body["left"] = exc.left
    return JSONResponse(body, status_code=STATUS.get(exc.kind, 400))


class LoginInfo(BaseModel):
    login_hint: str = ""
    idp_id: str = ""  # the provider the app asked for: start it straight away
    google_idp_id: str = ""  # a "Continue with Google" button on the screen
    apple_idp_id: str = ""
    ui_locale: str = ""  # the app's language (ui_locales), "" when it sent none


class CodeIn(BaseModel):
    email: str = Field(max_length=254)


class CodeOut(BaseModel):
    state: str


class VerifyIn(BaseModel):
    state: str = Field(max_length=2000)
    code: str = Field(max_length=20)


class IdpIn(BaseModel):
    idp_id: str = Field(max_length=100)


class IdpDoneIn(BaseModel):
    intent_id: str = Field(max_length=200)
    intent_token: str = Field(max_length=2000)


class Done(BaseModel):
    callback_url: str


def _request_id(raw: str) -> str:
    if not raw or len(raw) > 200:
        raise own_login.LoginError("expired")
    return raw


@router.get("/auth/login/{request_id}", response_model=LoginInfo)
def login_info(request_id: str):
    s = get_settings()
    try:
        d = own_login.describe(s, _request_id(request_id))
    except own_login.LoginError as exc:
        return _err(exc)
    return LoginInfo(login_hint=d["login_hint"], idp_id=d["idp_id"],
                     google_idp_id=s.oidc_google_idp_id.strip(),
                     apple_idp_id=s.oidc_apple_idp_id.strip(), ui_locale=d["ui_locale"])


@router.post("/auth/login/{request_id}/code", response_model=CodeOut)
def login_code(request_id: str, body: CodeIn, request: Request):
    s = get_settings()
    email = body.email.strip().lower()
    if not valid_email(email):
        return JSONResponse({"detail": "bad_email"}, status_code=422)
    if not mail.enabled(s):
        return _err(own_login.LoginError("unavailable"))
    try:
        from app.container import get_container

        repo = get_container().repo
        state, code = own_login.send_code(s, _request_id(request_id), email,
                                          client_address(request), repo=repo)
        from app import login_mail

        if code is not None:  # None: a review or test account, which has a fixed code
            login_mail.send(s, email, code, repo)
    except own_login.LoginError as exc:
        return _err(exc)
    except mail.MailError as exc:
        own_login.logger.warning("a sign-in code could not be sent: %s", exc)
        return _err(own_login.LoginError("unavailable"))
    return CodeOut(state=state)


@router.post("/auth/login/{request_id}/verify", response_model=Done)
def login_verify(request_id: str, body: VerifyIn):
    s = get_settings()
    try:
        rid = _request_id(request_id)
        email = own_login.check_code(s, rid, body.state, body.code)
        return Done(callback_url=own_login.finish_with_email(s, rid, email))
    except own_login.LoginError as exc:
        return _err(exc)


@router.post("/auth/login/{request_id}/idp")
def login_idp(request_id: str, body: IdpIn):
    s = get_settings()
    try:
        return {"auth_url": own_login.start_google(s, _request_id(request_id), body.idp_id)}
    except own_login.LoginError as exc:
        return _err(exc)


@router.post("/auth/login/{request_id}/idp/done", response_model=Done)
def login_idp_done(request_id: str, body: IdpDoneIn):
    s = get_settings()
    try:
        return Done(callback_url=own_login.finish_with_intent(
            s, _request_id(request_id), body.intent_id, body.intent_token))
    except own_login.LoginError as exc:
        return _err(exc)
