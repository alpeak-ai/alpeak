"""Sign-in configuration for the web app (DESIGN.md §14).

* GET /auth/config — public: whether the app signs in with an account, and where. The
  web app reads it at start, so one build works with or without sign-in.
* GET /auth/me — who this request is signed in as (for sign-out and settings).
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app import features, roles
from app.auth import get_user_id
from app.config import get_settings
from app.entitlements import Entitlement as E
from app.entitlements import free

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.account)])


class SignInOption(BaseModel):
    """A one-tap button on the sign-in screen: goes straight to that provider."""

    kind: str  # "apple" | "google"
    idp_id: str  # the provider's id at the identity service (ZITADEL)


class AuthConfigOut(BaseModel):
    mode: str  # "oidc" | "token"
    issuer: str = ""
    client_id: str = ""
    # The store app signs in under its own native client ('' = the web client's).
    native_client_id: str = ""
    # Apple first (Apple asks for it to be at least as prominent as other providers).
    sign_in_options: list[SignInOption] = []
    # Previews: each browser is served as a fresh new member (app.coach.test_member),
    # so a preview shows what someone new meets.
    new_member: bool = False
    # The server sends email ("you're in" once let in), so the waiting screen can say so.
    emails: bool = False
    # The new look is on for everyone (app.features): the first screen has no account to ask for.
    new_look: bool = False


class MeOut(BaseModel):
    signed_in: bool = True
    # An admin (app.roles): sees Admin and the server's set-up.
    admin: bool = False
    # The same, for web builds from before roles (rolling deploys); drop once none read it.
    owner: bool = False


@router.get("/auth/config", response_model=AuthConfigOut)
def auth_config() -> AuthConfigOut:
    s = get_settings()
    new_look = features.on_for_everyone("new_look")
    if not s.oidc_issuer:
        return AuthConfigOut(mode="token", new_member=s.env == "preview", new_look=new_look)
    from app import mail

    return AuthConfigOut(
        emails=mail.enabled(s), new_look=new_look,
        mode="oidc", issuer=s.oidc_issuer.rstrip("/"), client_id=s.oidc_client_id,
        native_client_id=s.oidc_native_client_id,
        sign_in_options=[
            SignInOption(kind=kind, idp_id=idp_id.strip())
            for kind, idp_id in (("apple", s.oidc_apple_idp_id), ("google", s.oidc_google_idp_id))
            if idp_id.strip()
        ],
    )


@router.get("/auth/me", response_model=MeOut)
def me(user_id: str = Depends(get_user_id)) -> MeOut:
    admin = roles.is_admin(user_id)
    return MeOut(admin=admin, owner=admin)
