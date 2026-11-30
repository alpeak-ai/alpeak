"""Sign-in configuration for the web app (DESIGN.md §14, §16 step 9).

* GET /auth/config — public: whether the app signs in with an account, and where. The
  web app reads it at start, so one build works with or without sign-in.
* GET /auth/me — who this request is signed in as (for sign-out and settings).
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.auth import get_user_id
from app.config import get_settings
from app.tenancy import is_owner

router = APIRouter()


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
    # PR previews: each browser is served as a fresh new member (app.coach.test_member),
    # so a preview shows what someone new meets.
    new_member: bool = False


class MeOut(BaseModel):
    signed_in: bool = True
    owner: bool = False


@router.get("/auth/config", response_model=AuthConfigOut)
def auth_config() -> AuthConfigOut:
    s = get_settings()
    if not s.oidc_issuer:
        return AuthConfigOut(mode="token", new_member=s.env == "preview")
    return AuthConfigOut(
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
    return MeOut(owner=is_owner(user_id))
