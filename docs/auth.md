# Account sign-in (ZITADEL)

The app runs in one of three modes, set by `AUTH_MODE` or, when that is empty, by which
settings are present:

| Mode | When | Who is signed in |
| --- | --- | --- |
| Accounts (`oidc`) | `OIDC_ISSUER` set (production) | Each visitor signs in at ZITADEL (passkey, email code, Google/Apple when enabled). The identity of the person who set the server up (`OIDC_OWNER_SUBJECT`) opens the existing data and becomes the first admin; anyone else with a verified email gets their own, empty account on first sign-in, active or waiting (see Who can join). |
| Shared token (`token`) | `APP_TOKEN` set (32+ characters outside dev and tests), no issuer (previews) | Everyone who reaches the site is its one user (an admin): the web proxy adds `APP_TOKEN` to every API call. Requests a browser sends from another website are refused. In production it answers only to names nobody else can point at the machine (localhost, IP addresses, home-network names, `.ts.net`) and those in `ALLOWED_HOSTS` or `PUBLIC_URL`. |
| Local (`local`) | nothing set | No token; only clients on the same machine. Dev and tests only (`APP_ENV` dev, test or e2e). |

**Fail closed.** Production is any `APP_ENV` except `dev`, `test`, `e2e` and `preview`,
and an unset `APP_ENV` is production too, so a typo such as `prod` gets every production
check. In production the API and the web container refuse to start
unless accounts mode is complete (`OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_OWNER_SUBJECT`,
and `OIDC_ADMIN_TOKEN` so deleting an account deletes its sign-in), and the API also
needs `ACCOUNT_HASH_KEY` (32+ characters), and `GARMIN_TOKEN_KEY` (a valid Fernet key) when
Garmin's official program is set up (`GARMIN_CLIENT_ID` + `GARMIN_CLIENT_SECRET`),
so a dropped or mistyped variable can't quietly make every visitor an admin. To run a
production server in token mode on purpose, set `ALLOW_TOKEN_AUTH_IN_PRODUCTION=true` on
both. Accounts mode always needs `OIDC_CLIENT_ID` (without it any token the instance issues
to any application would pass), and the local mode refuses to start anywhere but dev and
tests.

**Operator token.** In accounts mode `APP_TOKEN` is ignored. Scripts that need to call the
API as the first admin use `OPS_TOKEN` instead: at least 32 characters (`openssl rand -hex 32`),
never passed to the web container, and every use is logged. Empty = no static operator token.

**What the API checks on each token:** the issuer's signature (keys fetched at most once a
minute, so random tokens can't make it hammer ZITADEL), issuer, audience = the web or phone
app's client id, expiry, and that it is an access token (ID tokens carry `at_hash` or
`nonce` and are refused). Token checks run on worker threads, never on the event loop.

**Revocation and blocking.**
- Deleting an account refuses every token issued before the delete (another device, a
  request in flight), and refreshed ones too: only a token whose `auth_time` is after the
  delete opens the account again, empty. ZITADEL access tokens carry no `auth_time`, so in
  practice the old sign-in never comes back; in production it is deleted at ZITADEL with
  the account, and the person signs up again (same email = same user, no new trial).
- Work still running when an account is deleted (a chat turn, a sync) is wiped again when
  it ends.
- An admin can pause a member in Settings → Admin (`PUT /admin/members/{id}/access`):
  every request of theirs is refused at once (403 `account_blocked`) and the app shows
  "Your account is paused". Removing someone at ZITADEL alone leaves their current access
  token working until it expires, so keep ZITADEL's access-token lifetime short (below).
- A person who deleted their account and comes back with the same email continues their
  old user (no new trial) when their old sign-in is gone. A `+tag` in the address doesn't
  make a new person. The stored fingerprint of the email is an HMAC keyed with
  `ACCOUNT_HASH_KEY` (`openssl rand -hex 32`; fingerprints from before the key still match).

**Other origins.** The web app calls `/api` on its own origin. CORS allows only the phone
app's web views (`capacitor://localhost`, `https://localhost`), anything in `CORS_ORIGINS`,
and, in local mode, a dev server on any localhost port.

**What strangers can see.** `/healthz` answers only `ok`, `version` and `database`. It answers
503 when the database doesn't respond, so the container check and any monitor see it. The
setup details (store, provider, mode) are at `/healthz/details`, admins only.
The interactive API docs (`/docs`, `/openapi.json`) exist only in dev and tests, and the
debug routes (`/debug/*`) only in dev and tests (`APP_ENV` dev, test, e2e): never in production or on previews.

## ZITADEL setup (once)

1. ZITADEL Cloud instance in the Switzerland region; one project.
2. In the project, a **Web / User Agent** application with **PKCE**.
   - Redirect URIs: `https://<your domain>/auth/callback` and, for local testing,
     `http://localhost:5173/auth/callback` (needs **Development mode** on).
   - Post-logout URIs: the same addresses without `/auth/callback` and with no trailing slash, e.g. `https://gym.home.example`.
   - Token settings: auth token type **JWT** (the API checks tokens offline against the
     instance's published keys).
   - Refresh tokens on, so a session renews without a new sign-in.
   - Access token lifetime short (5 to 15 minutes; Settings → OIDC token lifetimes), so
     someone removed at ZITADEL loses access within minutes.
3. Login behaviour: passkeys and email one-time codes on; self-registration **off** while
   the app is invite-only (add people under Users).
4. Find your own user id: Users → you → the ID shown on the user page. That is
   `OIDC_OWNER_SUBJECT`.

## Sign in with Apple and Google

The sign-in screen shows **Continue with Apple** and **Continue with Google** above
**Sign in with email** for each provider whose ZITADEL id is set on the API. A tap goes
straight to Apple or Google (the app asks ZITADEL for that provider with the reserved scope
`urn:zitadel:iam:org:idp:id:<id>`), and the person comes back signed in. Nothing else
changes: our API still only sees ZITADEL's token, so accounts, the set-up account mapping and
account delete work the same. Without the ids the screen keeps its single Sign in button.

While the app is invite-only, set each provider to **link** to existing users, never
create new ones: you add the person under Users with their email as today, and the first
time they tap Apple or Google, ZITADEL links that sign-in to the user with the same
email (it may ask them once to confirm with a code sent to that email).
Apple's "Hide my email" gives a relay address that won't match: ask Apple users to share
their email, or add them with the relay address.

### Google (once)

1. Google Cloud console → a project (e.g. `alpeak`) → APIs & Services → OAuth consent
   screen: External, app name, support email, scopes `openid`, `email`, `profile` only
   (no review needed for these), then publish it to production.
2. ZITADEL console → Settings → Identity Providers → **Google**. Leave the form open: it
   shows the **callback URL** to give Google.
3. Google: Credentials → Create credentials → OAuth client ID → Web application.
   Authorized redirect URI = that ZITADEL callback URL. Copy the client id and secret.
4. ZITADEL form: paste them, scopes `openid profile email`, options: account creation
   **off** (invite-only), account linking **on**, automatic linking **check for existing
   email**, automatic update **on**. Save, then **Activate**.
5. Settings → Login Behavior and Security: external login allowed **on**.
6. Copy the provider's id (shown on its page and in its URL) into `OIDC_GOOGLE_IDP_ID`.

### Apple (once; needs the Apple Developer Program)

1. developer.apple.com → Certificates, Identifiers & Profiles → Identifiers:
   - the app's App ID `ai.alpeak.app` → tick **Sign in with Apple**;
   - a new **Services ID** (e.g. `ai.alpeak.signin`) → Sign in with Apple → Configure:
     primary App ID `ai.alpeak.app`, domain = the ZITADEL instance host
     (`your-instance.zitadel.cloud`), return URL = the callback URL ZITADEL shows
     in its Apple form.
2. Keys → new key with **Sign in with Apple** (primary App ID `ai.alpeak.app`). Download
   the `.p8` once; note the Key ID and your Team ID (top right of the page).
3. ZITADEL → Settings → Identity Providers → **Apple**: client id = the Services ID,
   Team ID, Key ID, upload the `.p8`, scopes `name email`, the same options as Google.
   Save, Activate, copy its id into `OIDC_APPLE_IDP_ID`.

Then set both ids on the API (Coolify) and redeploy it; the web app picks them up from
`GET /auth/config` on next open, and so does the phone app (its sign-in already opens in
the system browser, which Apple and Google both allow). The App Store asks for Sign in
with Apple whenever another provider like Google is offered; this covers it.

## Our own sign-in screen (optional)

By default people sign in on ZITADEL's own pages and get ZITADEL's emails. The app can show
its own screen instead, in its look and language, while ZITADEL still keeps the accounts,
checks Google and Apple, and issues the tokens (`app/own_login.py`):

- **Email:** the person types their address and gets a 6-digit code in an email from the
  app (needs email set up: `SMTP_HOST`, `MAIL_FROM`, `PUBLIC_URL`). A new address becomes a
  ZITADEL user with a verified email; nothing is created before the code is typed.
- **Google/Apple:** the screen sends the person to the provider through ZITADEL and back;
  a new provider account is linked to the user with the same verified email, or makes one.
- **Whose address:** an address belongs to the ZITADEL user whose email is verified. At
  ZITADEL anyone can change their own email to any address (unverified), so a user who only
  claims an address is never signed in to by proving it: its owner gets their own user.

Setup at ZITADEL (once), after deploying a version with this screen:

1. Give the service user behind `OIDC_ADMIN_TOKEN` (Org User Manager already) the
   instance role **Login Client** too: Instance → Administrators → Add, pick the
   service user, role `IAM_LOGIN_CLIENT`. Only that instance role may create and finish
   sign-in sessions. ZITADEL Cloud's free plan allows a single instance administrator, so
   there this needs a paid plan or a self-hosted ZITADEL.
2. Projects → your project → each application (web and phone app) → Login version →
   **Login V2**, custom base URL `https://<your app address>/auth`. ZITADEL then sends
   sign-ins to `/auth/login?authRequest=…` in the web app.

To go back to ZITADEL's pages, set the applications back to the login they used before. The codes and the
sign-in state live only in the browser (encrypted with a key derived from
`ACCOUNT_HASH_KEY`) and in this server's memory (tries and limits).

### App store review

Store reviewers need to sign in but can't read a mailbox. Set `REVIEW_LOGIN_EMAIL` (addresses
that hold no real data, comma-separated) and `REVIEW_LOGIN_CODE` (6 random digits) on the API:
those addresses then sign in with that code and get no email. Give each store its own
address, so one store's reviewer deleting the account doesn't leave the other an empty one. Give both to the store in its
review form. Leave them empty when you don't publish to a store.

## Turning it on

Set on the API (Coolify environment, or `services/api/.env` locally):

```
OIDC_ISSUER=https://your-instance.zitadel.cloud
OIDC_CLIENT_ID=<client id>
OIDC_OWNER_SUBJECT=<your ZITADEL user id>
```

and `OIDC_ISSUER` on the web service too (compose passes it), then redeploy both. The web
app reads `GET /auth/config` at start and shows the sign-in screen.

Set `OIDC_OWNER_SUBJECT` **before** your first sign-in: without it, your
identity would get a new, empty account instead of the existing data.

## Admins

Every account is a member or an admin (`app/roles.py`). An admin also runs the server:
Admin (members, allowance, who can join, the waiting list), the knowledge review, the
set-up and debug views, and preview test members. While the server has no admin, the
first sign-in that names the person setting it up becomes one: `OIDC_OWNER_SUBJECT`'s
sign-in, the operator token, or (without account sign-in) the shared token. After that,
an admin makes others admin, or members again, in Admin → Members. The server always
keeps at least one admin, and nobody removes their own admin role.

Admins follow the same rules as every member: they read and accept the privacy notice,
can be paused by another admin, and can delete their account once someone else is an
admin. What their coaching includes is their plan: the first admin starts on Included
(the full coach at no charge), which an admin can also give anyone in Admin → Members.
Only a server without account sign-in, which has one user running it for themselves,
skips the member rules (`app.tenancy.runs_own_server`).

## Deleting the sign-in when someone deletes their account

When a member deletes their account in the app (Settings → Your data), the API
erases their data and, with `OIDC_ADMIN_TOKEN` set, deletes their user at ZITADEL too
(`DELETE /v2/users/{id}`, which also ends their sessions). Without the token only our
data goes and the ZITADEL user stays (remove it by hand under Users). A delete that
can't reach ZITADEL is retried once a day.

Setup at ZITADEL (once):

1. Users → Service Users → New: e.g. `account-deleter`, access token type **Bearer**.
2. Organization → the ⋯ menu → Managers (Authorizations) → add `account-deleter` with
   the role **Org User Manager**.
3. Service user → Personal Access Tokens → New. Copy it into the API's environment as
   `OIDC_ADMIN_TOKEN` (Coolify, never in the repo), then redeploy the API.

What we keep after a delete: the account row without email or name, the plan type
(tier) and the coach-usage counts, and a sha256 fingerprint of the email, so someone who
signs up again with the same email continues their old (empty) account instead of
starting a new trial.

The phone app signs in with its own **Native** client at ZITADEL
(`OIDC_NATIVE_CLIENT_ID`).

Leave previews without `OIDC_*` (their redirect URLs are not registered at ZITADEL).

A preview opens as a fresh new member, not as its admin (`app/coach/test_member.py`):
the web app asks for a throwaway member at start and acts as it, so consent, setup and the
first plan look as they do for someone new. Settings → **Wipe all data** erases it and opens
as a new one; anything left is erased with the preview. Add `?as=owner` to the address to
use the preview as its admin, `?as=member` to go back. Never on production: there
the routes answer 404 and the header is refused.

## Who can join

ZITADEL decides who has a sign-in; the app decides who is a member
(`services/api/app/coach/access.py`).

- A first sign-in needs an email ZITADEL calls verified (403 `email_unverified` and
  nothing stored otherwise; the app asks them to confirm their email). Only verified
  emails are kept, shown in Admin or fingerprinted.
- The new account is **active** or **waiting**, by an admin's switch in Settings →
  Admin → Who can join: "People I let in" (the default: everyone waits) or "Anyone" (in
  straight away, up to a number of new members a day and a number of members in total,
  100 by default, 0 for no limit; past either they wait and get in on their own as room
  frees up, oldest first).
- Someone waiting gets 403 `access_pending` on every route but signing in, downloading
  and deleting their account; the app shows "You're on the list". Nothing runs for them
  and no model is called. An admin taps **Let in** in Admin; the trial starts then.
- An address on the landing page's waiting list can be **invited** from Admin: its first
  sign-in with that verified address gets in past the switch and both numbers. Signing up
  takes an address off the waiting list.
- With email set up (`SMTP_HOST`, `MAIL_FROM`, `PUBLIC_URL`), everyone let in gets a
  "you're in" email and every invited address an invitation (English and French); the
  waiting screen then promises that email. Without it Admin warns that nobody is told.
- Opening sign-ups needs ZITADEL to allow creating accounts (login settings: "Register
  allowed"); the app's own switch and caps then decide who becomes a member.
- Anyone still waiting after 30 days is removed like an account delete, sign-in included.
- Accounts from before the gate are active.
