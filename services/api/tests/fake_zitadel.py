"""Just enough of ZITADEL's v2 APIs, over real HTTP, for the own sign-in screen
(app.own_login): auth requests, users, email one-time codes, sessions, provider intents.

It keeps ZITADEL's rules that matter here: the service user's token on every call, an
email code challenge only for a user with the email-code method (which needs a verified
email), a session must be checked before it can finish an auth request, an auth request
finishes once, and an intent signs in only the user it is linked to.
"""

from __future__ import annotations

import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

TOKEN = "admin-pat"


class FakeZitadel:
    def __init__(self) -> None:
        z = self
        self.users: dict[str, dict[str, Any]] = {}
        self.requests: dict[str, dict[str, Any]] = {}  # auth requests by id
        self.finished: dict[str, str] = {}  # auth request -> user id
        self.sessions: dict[str, dict[str, Any]] = {}
        self.intents: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, str]] = []
        self.down = False
        self.last_profile: dict[str, Any] = {}

        class Handler(BaseHTTPRequestHandler):
            def _body(self) -> dict[str, Any]:
                n = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(n)) if n else {}

            def _go(self, method: str) -> None:
                z.calls.append((method, self.path))
                if z.down:
                    return self._send(503, {"message": "down"})
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return self._send(401, {"message": "unauthenticated"})
                code, out = z.handle(method, self.path, self._body())
                self._send(code, out)

            def do_GET(self):
                self._go("GET")

            def do_POST(self):
                self._go("POST")

            def do_PATCH(self):
                self._go("PATCH")

            def _send(self, code: int, body: dict[str, Any]) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()

    # --- set-up helpers for tests
    def new_request(self, scope: list[str] | None = None, login_hint: str = "",
                    ui_locales: list[str] | None = None) -> str:
        rid = "V2_" + secrets.token_hex(6)
        self.requests[rid] = {"id": rid, "scope": scope or ["openid", "email"],
                              "loginHint": login_hint, "uiLocales": ui_locales or []}
        return rid

    def add_user(self, email: str, verified: bool = True, otp: bool = False,
                 links: list[dict[str, str]] | None = None, state: str = "USER_STATE_ACTIVE") -> str:
        uid = str(len(self.users) + 1000)
        self.users[uid] = {"email": email, "verified": verified, "otp": otp,
                           "links": list(links or []), "state": state, "username": email}
        return uid

    def add_intent(self, idp_user: str, email: str, verified: bool = True,
                   linked_to: str = "", idp_id: str = "google-idp",
                   given: str | None = None, family: str = "Doe",
                   language: str = "und") -> tuple[str, str]:
        """An intent back from the provider. `given`/`family` are the names the provider
        sent ("" when it sent none: a Google account with no last name)."""
        iid, tok = "intent-" + secrets.token_hex(4), secrets.token_hex(8)
        self.intents[iid] = {"token": tok, "idp_id": idp_id, "idp_user": idp_user,
                             "email": email, "verified": verified, "linked_to": linked_to,
                             "given": email.split("@")[0].title() if given is None else given,
                             "family": family, "language": language}
        return iid, tok

    def user_by_email(self, email: str) -> tuple[str, dict[str, Any]] | None:
        """The user this address is verified for."""
        for uid, u in self.users.items():
            if u["email"].lower() == email.lower() and u["verified"]:
                return uid, u
        return None

    # --- the API
    def handle(self, method: str, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        parts = path.strip("/").split("/")
        if parts[:3] == ["v2", "oidc", "auth_requests"] and len(parts) == 4:
            req = self.requests.get(parts[3])
            if req is None:
                return 404, {"message": "not found"}
            if method == "GET":
                return 200, {"authRequest": req}
            if parts[3] in self.finished:
                return 400, {"message": "already handled"}
            sess = self.sessions.get(body.get("session", {}).get("sessionId", ""))
            if (sess is None or sess["token"] != body["session"].get("sessionToken")
                    or not sess["checked"]):
                return 400, {"message": "session not authenticated"}
            self.finished[parts[3]] = sess["user"]
            return 200, {"callbackUrl": f"https://app.test/auth/callback?code=c-{parts[3]}"}

        if path == "/v2/users" and method == "POST":
            email = body["queries"][0]["emailQuery"]["emailAddress"]
            return 200, {"result": [
                {"userId": uid, "state": u["state"], "human": {
                    "email": {"email": u["email"], "isVerified": u["verified"]}}}
                for uid, u in self.users.items() if u["email"].lower() == email.lower()]}
        if path == "/v2/users/human" and method == "POST":
            if any(u["username"] == body.get("username", body["email"]["email"])
                   for u in self.users.values()):
                return 409, {"message": "User already exists"}
            prof = body.get("profile", {})
            self.last_profile = prof
            if not prof.get("givenName") or not prof.get("familyName") or any(
                    not 1 <= len(str(prof.get(k, "x"))) <= 200
                    for k in ("givenName", "familyName", "displayName", "nickName")):
                return 400, {"message": "invalid AddHumanUserRequest.Profile"}
            uid = self.add_user(body["email"]["email"], bool(body["email"].get("isVerified")),
                                links=body.get("idpLinks"))
            self.users[uid]["username"] = body.get("username", body["email"]["email"])
            return 200, {"userId": uid}
        if parts[:2] == ["v2", "users"] and len(parts) == 4 and method == "POST":
            u = self.users.get(parts[2])
            if u is None:
                return 404, {"message": "user not found"}
            if parts[3] == "email":
                u["email"], u["verified"] = body["email"], bool(body.get("isVerified"))
                return 200, {}
            if parts[3] == "otp_email":
                if u["otp"]:
                    return 409, {"message": "OTP email already added"}
                if not u["verified"]:
                    return 412, {"message": "email not verified"}
                u["otp"] = True
                return 200, {}
            if parts[3] == "links":
                link = body["idpLink"]
                if link in u["links"]:
                    return 409, {"message": "link already exists"}
                u["links"].append(link)
                return 200, {}

        if path == "/v2/sessions" and method == "POST":
            uid = body["checks"]["user"]["userId"]
            u = self.users.get(uid)
            if u is None:
                return 404, {"message": "user not found"}
            sid, tok = "s-" + secrets.token_hex(4), secrets.token_hex(8)
            sess = {"user": uid, "token": tok, "checked": False, "otp": None}
            out: dict[str, Any] = {"sessionId": sid, "sessionToken": tok}
            intent = body["checks"].get("idpIntent")
            if intent:
                it = self.intents.get(intent["idpIntentId"])
                linked = it is not None and (it["linked_to"] == uid or any(
                    link.get("userId") == it["idp_user"] for link in u["links"]))
                if it is None or it["token"] != intent["idpIntentToken"] or not linked:
                    return 400, {"message": "intent invalid"}
                sess["checked"] = True
            if "otpEmail" in body.get("challenges", {}):
                if not u["otp"]:
                    return 412, {"message": "Errors.User.MFA.OTP.NotReady"}
                sess["otp"] = f"{secrets.randbelow(10**8):08d}"
                out["challenges"] = {"otpEmail": sess["otp"]}
            self.sessions[sid] = sess
            return 200, out
        if parts[:2] == ["v2", "sessions"] and method == "PATCH":
            sess = self.sessions.get(parts[2])
            if sess is None:
                return 404, {"message": "no session"}
            code = body.get("checks", {}).get("otpEmail", {}).get("code")
            if not code or code != sess["otp"]:
                return 400, {"message": "code invalid"}
            sess["checked"] = True
            sess["token"] = secrets.token_hex(8)
            return 200, {"sessionToken": sess["token"]}

        if path == "/v2/idp_intents" and method == "POST":
            self.last_intent_urls = body["urls"]
            return 200, {"authUrl": f"https://accounts.google.test/o/auth?idp={body['idpId']}"}
        if parts[:2] == ["v2", "idp_intents"] and len(parts) == 3 and method == "POST":
            it = self.intents.get(parts[2])
            if it is None or it["token"] != body.get("idpIntentToken"):
                return 400, {"message": "intent invalid"}
            out = {"idpInformation": {"idpId": it["idp_id"], "userId": it["idp_user"],
                                      "userName": it["email"]}}
            if it["linked_to"]:
                out["userId"] = it["linked_to"]
            else:
                # As ZITADEL fills it (user/v2 idpUserToAddHumanUser): the provider's
                # names as they came, empty included, and an email that asks for a code.
                out["addHumanUser"] = {
                    "username": it["email"],
                    "profile": {"givenName": it["given"], "familyName": it["family"],
                                "preferredLanguage": it["language"]},
                    "email": ({"email": it["email"], "isVerified": True} if it["verified"]
                              else {"email": it["email"], "sendCode": {}}),
                    "metadata": [],
                    "idpLinks": [{"idpId": it["idp_id"], "userId": it["idp_user"],
                                  "userName": it["email"]}],
                }
            return 200, out
        return 404, {"message": f"no route {method} {path}"}
