from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

# Everything else counts as production: a typo ("prod", "live")
# gets production's checks, never the shortcuts meant for these.
NON_PRODUCTION_ENVS = ("dev", "test", "e2e", "preview")


# Where the interactive API docs and the debug routes (wipe, raw conversation dumps) are
# served: only where the app is developed and tested. Never in production, and not on PR
# previews either, which run on real keys at an address others may reach.
DEV_ENVS = ("dev", "test", "e2e")


def debug_routes_on(app_env: str) -> bool:
    return app_env.strip().lower() in DEV_ENVS


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "alpeak"
    # dev, test, e2e, preview, or anything else = production (the default, so a server
    # started without it gets every production check). Local runs set APP_ENV=dev in .env.
    app_env: str = "production"
    tz: str = "Europe/Paris"
    # Logs (app.observability): level, and "json" (one object per line) or "text".
    # Empty format = json on a deployed server (production, preview), text elsewhere.
    log_level: str = "INFO"
    log_format: str = ""
    # Error tracking (app.error_tracking): a Sentry-compatible DSN (Sentry EU, or a
    # self-hosted Bugsink/GlitchTip). Empty = off.
    sentry_dsn: str = ""

    database_url: str = "sqlite:///./data/coach.db"

    # How requests are authenticated (DESIGN.md §14): "oidc" (account sign-in), "token"
    # (one shared APP_TOKEN, the web proxy adds it: everyone who reaches the site is its
    # one user), "local" (no token, loopback clients only; dev and tests). Empty = inferred:
    # oidc when OIDC_ISSUER is set, else token when APP_TOKEN is set, else local.
    # Production (APP_ENV=production) refuses to start in anything but a complete oidc
    # setup, unless ALLOW_TOKEN_AUTH_IN_PRODUCTION=true (token mode on purpose).
    auth_mode: str = ""
    allow_token_auth_in_production: bool = False
    # Auth: single shared bearer token for self-hosted v1 (DESIGN.md §14). Only used in
    # token mode: with account sign-in on it is ignored (see OPS_TOKEN).
    app_token: str = ""
    # Account sign-in mode only: a static operator token for scripts (it acts as the first admin) (at least 32
    # characters; every use is logged). Empty = none (the default).
    ops_token: str = ""
    # Browser origins allowed to call the API from another origin (CORS), comma-separated,
    # on top of the phone app's own (capacitor://localhost, https://localhost). The web
    # app itself is same-origin (/api), so it needs no entry.
    cors_origins: str = ""
    # Shared-token mode in production (a self-hosted server): the public names the server
    # answers to, comma-separated (e.g. "coach.example.com"), on top of PUBLIC_URL's. Not
    # needed for localhost, an IP address, a name on your own network (no dot, .local,
    # .lan, .internal, .home.arpa) or Tailscale's .ts.net: nobody else can point those at
    # your machine. Any other name is refused, so a website you visit can't reach the app
    # by pointing a name of its own at it (app/auth.py).
    allowed_hosts: str = ""
    # Key for the fingerprint of a deleted account's email (HMAC-SHA256), so the stored
    # value can't be reversed by hashing guessed addresses. Empty = a bare hash (legacy).
    account_hash_key: str = ""
    # Account sign-in (OpenID Connect, e.g. ZITADEL; DESIGN.md §14). Set the issuer to turn
    # it on: requests then carry the provider's access token (a JWT) and each identity
    # maps to its own user. OIDC_OWNER_SUBJECT is the owner's `sub` at that provider: that
    # identity signs in to the existing (single-user) data. APP_TOKEN is ignored then
    # (OPS_TOKEN is for scripts) and the web proxy stops injecting it.
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    # The provider's client for the store app (DESIGN.md): a native app whose
    # redirect is the app's private scheme. Its tokens are accepted alongside the web ones.
    oidc_native_client_id: str = ""
    oidc_owner_subject: str = ""
    # A ZITADEL service user's personal access token (role Org User Manager): lets deleting
    # an account in the app delete the sign-in at ZITADEL too. Empty = only our data goes.
    oidc_admin_token: str = ""
    # One-tap sign-in with Apple / Google: the identity provider ids ZITADEL gives these
    # providers (Settings -> Identity Providers). Empty = no button; the provider's own page
    # still lists every option it has.
    oidc_apple_idp_id: str = ""
    oidc_google_idp_id: str = ""
    # App store review: addresses (comma-separated, one per store) that sign in with a fixed
    # 6-digit code instead of an emailed one, because the store's reviewers can't read a
    # mailbox. Both empty = off.
    # Use an address that holds no real data, and a code nobody can guess; the usual
    # limits (5 tries a code, 5 codes an hour) still apply.
    review_login_email: str = ""
    review_login_code: str = ""

    # The hosted service's waitlist on its public website (Cloudflare):
    # Admin pulls new sign-ups from here into the app and then removes them there. The app
    # only calls out; nothing on this server is exposed. Empty URL = local list only.
    waitlist_remote_url: str = ""  # e.g. https://alpeak.ai/api/waitlist
    waitlist_sync_token: str = ""
    # Sign-ups straight to this server (POST /waitlist, the app's own /welcome page):
    # "on" or "off". Empty = off in production, where the public page on Cloudflare (bot
    # check, rate rule) takes sign-ups and this server only imports them; on elsewhere.
    waitlist_signup: str = ""

    # LLM
    # Mistral (EU) by default: the privacy notice promises a European AI service, so a
    # deployment that forgets LLM_PROVIDER must not send health data elsewhere.
    llm_provider: str = "mistral"  # "mistral" | "anthropic" | "google" | "openai_compatible"
    anthropic_api_key: str = ""
    google_api_key: str = ""
    mistral_api_key: str = ""
    # Mistral's EU endpoint: requests are processed in the EU/EFTA, which is what the privacy
    # notice promises (the global api.mistral.ai stores in the EU but makes no promise about
    # where it processes). Same key; Mistral lists it about 10% above the global price.
    mistral_server_url: str = "https://api.eu.mistral.ai"
    # LLM_PROVIDER=openai_compatible: any service that speaks the OpenAI Chat Completions
    # API (a local Ollama or vLLM, an EU host of open models, DeepSeek...). Whoever runs the
    # server picks where conversations go, so the privacy notice must say so.
    #   OPENAI_COMPATIBLE_BASE_URL  e.g. http://localhost:11434/v1 or https://api.deepseek.com
    #   OPENAI_COMPATIBLE_API_KEY   empty for a local server that takes none
    #   OPENAI_COMPATIBLE_MODELS    one model for every task, or "cheap=a,mid=b,premium=c"
    #   OPENAI_COMPATIBLE_PRICES    USD per 1M tokens for models the app has no price for:
    #                               "model=in/out" or "model=in/out/cached", comma-separated
    #                               ("0/0" for a model you run yourself). Spend is metered
    #                               against allowances, so an unpriced model is refused.
    #   OPENAI_COMPATIBLE_EXTRA_BODY  optional JSON object added to every request, for a
    #                               service's own options, e.g. on OpenRouter
    #                               {"provider": {"order": ["deepseek"]}} to prefer a host
    openai_compatible_base_url: str = ""
    openai_compatible_api_key: str = ""
    openai_compatible_models: str = ""
    openai_compatible_prices: str = ""
    openai_compatible_extra_body: str = ""
    # Model tier for the chat coach: "" keeps the routing default (cheap), or "mid" /
    # "premium". Lets an eval run compare tiers without a code change (tests/evals).
    llm_chat_tier: str = ""

    # Encrypts the members' Garmin tokens at rest (app/integrations/garmin/token_vault.py):
    # a Fernet key (`python -c "from cryptography.fernet import Fernet;
    # print(Fernet.generate_key().decode())"`). Empty = tokens stay plain JSON.
    # Losing it means members connect Garmin again; keep it with the other Coolify env vars.
    garmin_token_key: str = ""
    # Garmin's official developer program, a private add-on of the hosted service
    # (app/extensions.py): members connect on Garmin's own consent page and Garmin sends
    # their new data to us. Both set = Garmin is offered to every member; empty = not at
    # all. The tokens are kept encrypted with GARMIN_TOKEN_KEY.
    garmin_client_id: str = ""
    garmin_client_secret: str = ""

    # Per-user hard monthly LLM budget in USD (DESIGN.md §2.10/§8). 0 = no cap.
    # At the cap, POST /chat pauses with an explicit budget-reached state;
    # non-chat features are unaffected.
    llm_monthly_budget_usd: float = 0.0

    # Coaching allowance for everyone not on Included (DESIGN.md, cost control):
    # the DEFAULTS until an admin sets them in the app (admin API, stored in the
    # database). Monthly LLM spend per tier, in USD. Free has none. Background work (profile
    # learning, knowledge synthesis, summaries) pauses at `allowance_background_share` of
    # it so the athlete's own chat keeps working longest.
    allowance_trial_usd: float = 1.5
    allowance_coach_usd: float = 1.5
    allowance_background_share: float = 0.8
    trial_days: int = 30
    # Payments (app.billing): who takes the money for a Coach subscription or pass. Empty
    # or "none" (the default, and every self-hosted server unless whoever runs it wants to
    # charge): no payments, an admin sets plans by hand in Admin.
    billing_provider: str = ""
    # Stripe (BILLING_PROVIDER=stripe, app/billing/stripe.py), with Managed Payments: Stripe
    # is the seller. The API key (a restricted key is enough: Checkout Sessions, Customer
    # portal and Subscriptions write, Prices read) and the webhook signing secret are
    # server-only secrets; a test-mode key until the server goes live. Price ids come from
    # the Stripe Dashboard: the monthly subscription and the fixed offers paid once for 3,
    # 6 or 12 months (one-time prices, never renewed). People come back to PUBLIC_URL.
    stripe_api_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_price_monthly: str = ""
    stripe_price_3_months: str = ""
    stripe_price_6_months: str = ""
    stripe_price_12_months: str = ""
    # Stripe's API address; empty = api.stripe.com. Only tests set it.
    stripe_api_url: str = ""
    # Test payments for admins (app/billing/stripe.py): a Stripe sandbox next to the live
    # account, so an admin can buy with a test card on the real server. Both set = admins
    # see "Test payment" at checkout; everyone else always pays live. Prices are found in
    # the sandbox by their lookup keys (stripe.LOOKUP_KEYS); its webhook points at the same
    # address as the live one, and its events are told apart by this secret.
    stripe_test_api_key: str = ""
    stripe_test_webhook_secret: str = ""
    # Purchases in the phone app (Apple and Google, app/billing/revenuecat.py): RevenueCat
    # sends what the stores tell it to POST /billing/webhooks/revenuecat with this value as
    # its Authorization header (set the same in RevenueCat's webhook settings). Empty: the
    # phone app sells nothing. Independent of BILLING_PROVIDER (the website's).
    revenuecat_webhook_secret: str = ""
    # RevenueCat's public SDK keys (Project settings > API keys: the Apple App Store and
    # Google Play ones). Public by design: the phone app reads them from /billing/config to
    # show the store's prices and buy. Empty: no buying in the app on that platform.
    revenuecat_apple_key: str = ""
    revenuecat_google_key: str = ""
    # RevenueCat's secret API key (V2, only "Subscriptions: read & write" under customer
    # information) and the project's id (Project settings > General): move a store
    # subscription's next payment a month later for a free month (app/billing/invites.py).
    # Either empty: those months wait.
    revenuecat_secret_key: str = ""
    revenuecat_project_id: str = ""
    # RevenueCat's API address; empty = api.revenuecat.com. Only tests set it.
    revenuecat_api_url: str = ""
    # Phone notifications (app/push.py), sent straight to Apple and Google, no service in
    # between. iPhone: an APNs auth key (Apple Developer > Keys, "Apple Push Notifications
    # service"): the .p8 file's text, its key id and the team id; APNS_TOPIC is the app's
    # bundle id; APNS_SANDBOX=true for builds run from Xcode. Android: the Firebase
    # project's service account key (Project settings > Service accounts > Generate new
    # private key), the whole JSON. Empty: no notifications on that platform.
    apns_key: str = ""
    apns_key_id: str = ""
    apns_team_id: str = ""
    apns_topic: str = "ai.alpeak.app"
    apns_sandbox: bool = False
    fcm_service_account: str = ""
    # Where Firebase is reached (tests point it at a local server).
    fcm_host: str = "https://fcm.googleapis.com"
    # Google Play's release notes, for the phone app's "new version" line (app.versions):
    # read with the same service account, once it is invited in Play Console (Users and
    # permissions, view only).
    play_host: str = "https://androidpublisher.googleapis.com"
    # The App Store's review state, for admins (app.stores): an App Store Connect API key
    # (Users and Access > Integrations > Team Keys, role Developer): the .p8 file's text, its
    # key id and the issuer id. Empty: only the version people can get is known.
    asc_private_key: str = ""
    asc_key_id: str = ""
    asc_issuer_id: str = ""
    asc_host: str = "https://api.appstoreconnect.apple.com"
    # Email (app.mail): the few emails the app sends (the reminder before an account unused
    # for three months is deleted). Plain SMTP, so any provider works (an Infomaniak
    # mailbox, Scaleway TEM, Postmark...). Empty SMTP_HOST: no email at all, and nothing
    # that needs one (joining emails, alerts) happens. SMTP_SECURITY: "starttls" (port
    # 587), "ssl" (port 465) or "none" (tests only).
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: str = "starttls"
    smtp_username: str = ""
    smtp_password: str = ""
    mail_from: str = ""  # e.g. "Alpeak <hello@alpeak.ai>"
    # The app's public address, for links in emails (e.g. https://app.alpeak.ai).
    public_url: str = ""
    # Where alert emails go (app.alerts): errors, the model service refusing the account,
    # bursts of failed model calls. Empty = SMTP_USERNAME (else the MAIL_FROM address);
    # "off" = no alerts. Production only, and only once email is set up.
    alert_email: str = ""
    # Everyone not on Included together, per month: past it, their coach pauses (0 = no ceiling).
    members_monthly_ceiling_usd: float = 10.0
    # Trial accounts together may use only this share of that ceiling, so a few throwaway
    # trials can't pause the coach for members on Coach (1 = no separate trial limit).
    trial_ceiling_share: float = 0.5

    # Google Maps key for the gyms in the town they travel to (app/gyms.py; Places API (New)
    # only). Empty = no list, a link to Google Maps instead.
    google_places_api_key: str = ""

    # Abuse guards on the routes that call the model.
    # Each member may start this many model turns (chat, message-driven adapt) per
    # window; Included is exempt. Everyone runs one model turn at a time.
    llm_rate_limit_turns: int = 20
    llm_rate_limit_window_seconds: int = 600
    # After this many failed model calls in the window (timeouts, provider errors) a
    # member's next turn waits: a turn that keeps failing is not retried at full speed.
    llm_failed_calls_limit: int = 6
    # Each member may make this many changing requests (anything but GET) per window, so
    # a script can't fill the database; far above what using the app does. Included is exempt.
    write_rate_limit_requests: int = 300
    write_rate_limit_window_seconds: int = 600
    # Reading requests per member per window (the app polls a little; a script loops),
    # and the lower cap for the two reads that rebuild or dump everything (the profile,
    # the data download). Included is exempt.
    read_rate_limit_requests: int = 1200
    heavy_read_rate_limit_requests: int = 60
    read_rate_limit_window_seconds: int = 600
    # Records a member's phone may upload per day (the first sync sends about 1,400).
    upload_rows_per_day: int = 6000
    # Gym searches a member may make per day (app/gyms.py): Google charges for each.
    gym_searches_per_day: int = 20
    # Address suggestions they may be shown per day while typing (one per few letters).
    place_suggestions_per_day: int = 300
    # First weeks the model writes per day for people who have no account yet, all together
    # (app/routers/setup.py); past it they see the days without the exercises. 0 = no cap.
    guest_weeks_per_day: int = 300
    # One chat turn stops calling the model once it has cost this much (USD).
    chat_turn_max_usd: float = 0.10

    # AI engine tuning
    context_token_budget: int = 12_000
    compaction_turn_threshold: int = 16
    recent_turns_verbatim: int = 6
    # Compaction re-summarizes only once this many older messages are not yet covered by
    # the rolling summary (batches the LLM call instead of paying for one every turn).
    compaction_batch_messages: int = 6
    # Chat retention: messages older than this many days are deleted from the transcript
    # once the rolling summary covers them (durable facts already live in the profile).
    # 0 keeps everything. The newest `chat_min_kept_messages` are always kept.
    chat_retention_days: int = 90
    chat_min_kept_messages: int = 100
    # Hard cap on the LLM rolling summary (tokens); assemble_context also caps it at 40%
    # of context_token_budget.
    rolling_summary_max_tokens: int = 800
    # Per-request LLM timeout (seconds). Bounds any single provider call so a slow/blocked
    # network fails fast instead of hanging the request (or a test run) indefinitely.
    llm_timeout_seconds: float = 30.0
    # A streamed call that hasn't sent its first piece after this many seconds gets a
    # second copy beside it; the first to speak is used (app/llm/streaming.py). Most
    # calls start in about a second; a stalled one sat silent 20-50 s (2026-11-30).
    # 0 = never send a second copy.
    llm_hedge_after_seconds: float = 4.0

    # Knowledge curation state (DESIGN.md): the curation queue, audit log and
    # synthesized packs, as one JSON file. Empty = in memory only (lost on restart).
    knowledge_state_path: str = ""

    @property
    def env(self) -> str:
        return self.app_env.strip().lower()

    @property
    def is_production(self) -> bool:
        """Production unless APP_ENV names one of NON_PRODUCTION_ENVS."""
        return self.env not in NON_PRODUCTION_ENVS

    @property
    def llm_offline(self) -> bool:
        """No key configured for the selected provider → no LLM: the gateway refuses to
        answer (LLMNotConfiguredError) and chat is disabled (503 no_llm_key + the UI's
        "coach offline" state). Everything except chat keeps working keyless."""
        if self.llm_provider == "anthropic":
            return not self.anthropic_api_key
        if self.llm_provider == "google":
            return not self.google_api_key
        if self.llm_provider == "mistral":
            return not self.mistral_api_key
        if self.llm_provider == "openai_compatible":
            return not (self.openai_compatible_base_url.strip()
                        and self.openai_compatible_models.strip())
        return True


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
