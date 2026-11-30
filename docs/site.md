# Public site: alpeak.ai on Cloudflare Pages

The marketing landing page, the privacy policy and the waitlist live on Cloudflare Pages
(free plan), separate from the app server: nothing in this setup opens a door into it.

```
visitor ──> alpeak.ai (Cloudflare Pages)
              ├─ /                    landing page   (apps/web/public/welcome/index.html)
              ├─ /how-it-works.html, /pricing.html, /open-source.html   sub-pages (same folder, shared site.css)
              ├─ /privacypolicy.html  privacy policy (apps/web/public/privacypolicy.html)
              └─ /api/waitlist        Pages Function (site/functions/api/waitlist.js) ──> D1 "alpeak-waitlist"
app server     ── outbound, when the owner opens Admin ──> GET/DELETE alpeak.ai/api/waitlist
```

- **One source for the pages.** `site/build.mjs` copies the landing page and privacy policy
  from `apps/web/public` into `site/dist` (the landing page becomes `/`, its "Sign in" link
  is dropped while the app isn't public; set `APP_URL` at build time to bring it back).
  `/welcome/` and `/about.html` redirect to `/`.
- **Waitlist.** Same contract as the app's own `POST /waitlist`: one entry per address in
  lower case, always the same 202 answer, plain addresses only (letters, digits, `. _ % + -`;
  nothing a spreadsheet would run as a formula), JSON bodies up to 1 KB, hidden `website`
  field for bots, 5 tries per client per hour (keyed on a hash of `CF-Connecting-IP`, IPv6 by
  /64, kept an hour; counted and recorded in one statement so a parallel burst can't slip
  past), at most 300 new addresses an hour and 5,000 in all. Past a cap the page says the
  list is full (503) to everyone, listed or not, and the function logs why. A sign-up also
  needs a Turnstile token Cloudflare accepts (below); that is the check that actually stops
  scripts, so without the secret the function refuses every sign-up (the deploy stops before
  that). The bot checks run before anything is written to D1. Local tests turn the check off
  with the binding `WAITLIST_BOT_CHECK=off`, never set on Cloudflare.
  The token must also have been issued for this page's own address (the name the request
  came in on); if the page is ever served under several names, list them in the optional
  binding `TURNSTILE_HOSTNAMES` (comma separated). A request with no token at all is
  refused before anything is counted, so it can't use up a visitor's five tries. The
  per-visitor key is a keyed hash (the optional binding `WAITLIST_HASH_KEY`, else the sync
  token), so the stored value can't be turned back into an address by guessing.
- **The app takes no sign-ups itself in production.** The app's own `POST /waitlist` (its
  `/welcome` page) answers 503 "join at alpeak.ai" when `APP_ENV=production`, so the only
  public way in is this page and its bot check. `WAITLIST_SIGNUP=on|off` overrides that.
- **Getting sign-ups into the app.** With `WAITLIST_REMOTE_URL` and `WAITLIST_SYNC_TOKEN`
  set on the API, opening the Waiting list in Admin pulls new sign-ups from Cloudflare
  (`GET`, bearer token), stores them, then removes them there (`DELETE`). So the app's
  database stays the one list: removing someone in Admin, or `DELETE /me`, leaves no copy
  on Cloudflare. If Cloudflare can't be reached, Admin shows the local list and the
  sign-ups wait for the next open, and Admin says that they didn't come in. Without the token the read/delete endpoints answer 404.
- **Deploy.** `.github/workflows/site.yml` on pushes to main that touch the site (or by
  hand): builds, creates the Pages project `alpeak` the first time, sets the sync token as a
  Pages secret, deploys. CI's `site` job runs the real function under `wrangler pages dev`
  with a local D1 database (`site/test/`).

The D1 database `alpeak-waitlist` (Western Europe) was created on 2026-11-27; its id is in
`site/wrangler.toml` (not a secret). The function also creates its tables if missing.

## One-time setup

### 1. Cloudflare API token for GitHub (owner)

1. Cloudflare dashboard → top-right profile icon → **My Profile** → **API Tokens** →
   **Create Token** → **Custom token: Get started**.
2. Name: `alpeak site deploy (GitHub)`.
3. Permissions (all **Account**): **Cloudflare Pages: Edit**, **D1: Edit**.
4. Account Resources: Include → your account. **Continue to summary** → **Create Token**.
   Copy the token (shown once).
5. Account ID: dashboard home → **Workers & Pages** → it's in the right-hand column
   (**Account ID**, copy button).

### 2. GitHub repo secrets (owner)

GitHub → alpeak-ai/alpeak → **Settings** → **Secrets and variables** → **Actions** →
**New repository secret**, three times:

| Name | Value |
| --- | --- |
| `CLOUDFLARE_API_TOKEN` | the token from step 1 |
| `CLOUDFLARE_ACCOUNT_ID` | the account id from step 1 |
| `WAITLIST_SYNC_TOKEN` | a random string of 32+ characters (`openssl rand -hex 32`); the same value goes into Coolify in step 4 |

Then **Actions** → **Public site** → **Run workflow** (main). The site is now live at
`https://alpeak.pages.dev` (Cloudflare adds a suffix if that name is taken; the run log
prints the address).

### 3. alpeak.ai → Cloudflare (owner; domain stays registered at Infomaniak)

1. Cloudflare dashboard → **Add a domain** → `alpeak.ai` → **Free** plan → keep the
   suggested DNS records (there are none yet) → Continue. Cloudflare shows two nameservers
   like `xxx.ns.cloudflare.com`.
2. Infomaniak Manager → **Domains** → `alpeak.ai` → **DNS servers** (Serveurs DNS) →
   **Modify** → **Use other DNS servers** → paste the two Cloudflare nameservers → Save.
   (If Infomaniak offers to keep DNSSEC on, turn it off first; it can be re-enabled from
   Cloudflare later.)
3. Wait for Cloudflare's email "alpeak.ai is now active" (minutes to a few hours).
4. Cloudflare → **Workers & Pages** → **alpeak** → **Custom domains** → **Set up a custom
   domain** → `alpeak.ai` → Activate. Repeat for `www.alpeak.ai`. Cloudflare adds the DNS
   records and the HTTPS certificate itself.

Keeping Infomaniak's DNS instead also works for `www.alpeak.ai` (CNAME to
`alpeak.pages.dev`), but the bare `alpeak.ai` needs the zone on Cloudflare, so moving the
nameservers is the simple path.

### 4. The app pulls sign-ups (Claude, via the operator's ops session on the server)

In Coolify, on the app: `WAITLIST_REMOTE_URL=https://alpeak.ai/api/waitlist` (or the
`pages.dev` address until the domain is active) and `WAITLIST_SYNC_TOKEN=` the value from
step 2, then redeploy. Opening Admin → Waiting list shows the landing page's sign-ups.

### Turnstile bot check on the sign-up form (required)

1. Cloudflare dashboard → **Turnstile** → **Add widget**. Name `alpeak waitlist`, hostnames
   `alpeak.ai`, `www.alpeak.ai`, `alpeak.pages.dev`; widget mode **Managed**. Copy the
   **Site key** and the **Secret key**.
2. GitHub → alpeak-ai/alpeak → **Settings** → **Secrets and variables** → **Actions**:
   - **Variables** tab → **New repository variable** `TURNSTILE_SITE_KEY` = the site key.
   - **Secrets** tab → **New repository secret** `TURNSTILE_SECRET_KEY` = the secret key.
   The deploy stops if either is missing.
3. **Actions** → **Public site** → **Run workflow** (main). The form then shows Cloudflare's
   check only when Cloudflare isn't sure (invisible for most visitors), and the function
   refuses sign-ups without a valid token.

With the site key set, `site/build.mjs` also adds `https://challenges.cloudflare.com` to the
page's Content-Security-Policy (`script-src`, `connect-src`, `frame-src`).

Alternatively (or as well), a Cloudflare **Security** → **WAF** → **Rate limiting rules** rule
on `POST /api/waitlist` (e.g. 10 requests per 10 minutes per IP, block for 1 hour) stops a
flood before the function runs. The free plan allows one such rule.
