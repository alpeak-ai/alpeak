// Waitlist for the public landing page (Cloudflare Pages Function, D1 binding DB).
//
// POST /api/waitlist              public: { email, website, turnstile? } -> 202 { status: "on_list" }
//   Same answer whether or not the address was already listed, so nobody can check who
//   signed up. Same contract as the app's own POST /waitlist. Defences, cheapest first,
//   and no address is written to the database before the bot checks pass:
//   - small JSON bodies only (1 KB, counted as it is read, whatever the headers say);
//   - a plain address shape (letters, digits, . _ % + -), nothing a spreadsheet would run;
//   - a hidden `website` field that only form-filling bots fill;
//   - 5 tries per client per hour, counted and recorded in one statement so a parallel
//     burst can't slip through; IPv6 clients are keyed by their /64. Counted before the
//     bot check, which is a call to Cloudflare for every try;
//   - Cloudflare Turnstile (TURNSTILE_SECRET_KEY), the check that stops scripts. Without
//     the secret, sign-ups are refused; only local tests turn it off (WAITLIST_BOT_CHECK=off);
//   - at most 300 new addresses an hour and 5,000 in all. Past either, the page says so
//     (503) to everyone, listed or not, instead of pretending to sign people up.
// GET /api/waitlist               app only (Bearer WAITLIST_SYNC_TOKEN): oldest 1,000 entries
// DELETE /api/waitlist            app only: { emails: [...] } removes imported entries
//
// The app's Admin screen pulls the list into its own database and then deletes it here,
// so Cloudflare only ever holds sign-ups that haven't been picked up yet.

// Kept in step with services/api/app/routers/waitlist.py.
const EMAIL = /^[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$/;
const MAX_ENTRIES = 5000;
const PER_HOUR = 300;
const PER_CLIENT = 5;
const WINDOW_MS = 3600 * 1000;
const MAX_BODY = 1024;
const PAGE = 1000;
const VERIFY_URL = 'https://challenges.cloudflare.com/turnstile/v0/siteverify';
const BAD_EMAIL = "That doesn't look like an email address.";

function validEmail(email) {
  // A leading = + - @ is how a spreadsheet formula starts; real addresses don't need it.
  return email.length <= 254 && EMAIL.test(email) && !/^[=+\-@]/.test(email);
}

let ready = null;
function schema(db) {
  ready ??= db.batch([
    db.prepare('CREATE TABLE IF NOT EXISTS waitlist (email TEXT PRIMARY KEY, created_at TEXT NOT NULL)'),
    db.prepare('CREATE TABLE IF NOT EXISTS hits (client TEXT NOT NULL, at INTEGER NOT NULL)'),
    db.prepare('CREATE INDEX IF NOT EXISTS ix_hits ON hits (client, at)'),
    // The hourly clean-up deletes by time alone: without this it reads the whole table.
    db.prepare('CREATE INDEX IF NOT EXISTS ix_hits_at ON hits (at)'),
    db.prepare('CREATE INDEX IF NOT EXISTS ix_waitlist_created ON waitlist (created_at)'),
  ]).catch((e) => { ready = null; throw e; });
  return ready;
}

function json(body, status) {
  return new Response(body === null ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
}

// One person on IPv6 usually holds a whole /64, so that's the unit we count.
function clientAddress(ip) {
  if (!ip || !ip.includes(':')) return ip || 'unknown';
  let [head, tail = ''] = ip.toLowerCase().split('::');
  const left = head ? head.split(':') : [];
  const right = tail ? tail.split(':') : [];
  const groups = ip.includes('::') ? [...left, ...Array(Math.max(0, 8 - left.length - right.length)).fill('0'), ...right] : left;
  return groups.slice(0, 4).map((g) => g.replace(/^0+(?=.)/, '')).join(':') + '::/64';
}

// Only a keyed hash of the caller's address is kept, and only for an hour. Keyed with a
// secret of this deployment (HMAC), so the stored value can't be turned back into an
// address by hashing every address there is (a plain hash of an IPv4 address can).
async function clientKey(request, env) {
  const ip = clientAddress(request.headers.get('CF-Connecting-IP'));
  const secret = env.WAITLIST_HASH_KEY || env.WAITLIST_SYNC_TOKEN || env.TURNSTILE_SECRET_KEY || 'alpeak-waitlist';
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey('raw', enc.encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const mac = await crypto.subtle.sign('HMAC', key, enc.encode('alpeak-waitlist:' + ip));
  return [...new Uint8Array(mac)].slice(0, 16).map((b) => b.toString(16).padStart(2, '0')).join('');
}

// The per-visitor counters older than the window. Run on every call, also the app's own
// (it reads this list whenever Admin opens), so they don't wait for the next sign-up.
function purgeHits(db, now) {
  return db.prepare('DELETE FROM hits WHERE at < ?').bind(now - WINDOW_MS);
}

// The token must have been issued for this site: the page's own host, or one of
// TURNSTILE_HOSTNAMES (comma separated) when the page is served under several names.
function expectedHosts(env, request) {
  const listed = (env.TURNSTILE_HOSTNAMES || '').split(',').map((h) => h.trim().toLowerCase()).filter(Boolean);
  return listed.length ? listed : [new URL(request.url).hostname.toLowerCase()];
}

function authorized(request, env) {
  const token = env.WAITLIST_SYNC_TOKEN || '';
  const given = (request.headers.get('Authorization') || '').replace(/^Bearer\s+/i, '');
  if (token.length < 32 || given.length !== token.length) return false;
  let diff = 0;
  for (let i = 0; i < token.length; i++) diff |= token.charCodeAt(i) ^ given.charCodeAt(i);
  return diff === 0;
}

// Reads a JSON body of at most `limit` bytes; null when it isn't one. The bytes are
// counted as they arrive, so a body sent without a length (chunked) or with a false one
// is cut off at the limit instead of being read whole.
async function smallJson(request, limit) {
  if (!(request.headers.get('Content-Type') || '').toLowerCase().startsWith('application/json')) return null;
  const declared = request.headers.get('Content-Length');
  if (declared !== null && !(Number(declared) <= limit)) return null;
  if (!request.body) return null;
  const reader = request.body.getReader();
  const chunks = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > limit) { await reader.cancel().catch(() => {}); return null; }
    chunks.push(value);
  }
  const bytes = new Uint8Array(size);
  let at = 0;
  for (const c of chunks) { bytes.set(c, at); at += c.byteLength; }
  try { return JSON.parse(new TextDecoder().decode(bytes)); } catch { return null; }
}

async function humanCheck(env, token, request) {
  const secret = env.TURNSTILE_SECRET_KEY;
  if (!secret) {
    if (env.WAITLIST_BOT_CHECK === 'off') return 'ok';  // local tests only
    console.error('waitlist: TURNSTILE_SECRET_KEY is not set, refusing sign-ups (docs/site.md)');
    return 'unavailable';
  }
  if (typeof token !== 'string' || !token || token.length > 2048) return 'refused';
  const form = new FormData();
  form.append('secret', secret);
  form.append('response', token);
  const ip = request.headers.get('CF-Connecting-IP');
  if (ip) form.append('remoteip', ip);
  try {
    const res = await fetch(VERIFY_URL, { method: 'POST', body: form, signal: AbortSignal.timeout(8000) });
    const outcome = await res.json();
    if (!outcome.success) return 'refused';
    // A token solved on another site with the same widget settings is not ours.
    const host = typeof outcome.hostname === 'string' ? outcome.hostname.toLowerCase() : '';
    if (!expectedHosts(env, request).includes(host)) {
      console.error('waitlist: Turnstile token was issued for another host');
      return 'refused';
    }
    return 'ok';
  } catch (e) {
    console.error('waitlist: Turnstile check failed', e);
    return 'unavailable';
  }
}

export async function onRequestPost({ request, env }) {
  const body = await smallJson(request, MAX_BODY);
  if (!body || typeof body !== 'object') return json({ detail: BAD_EMAIL }, 422);
  const email = typeof body.email === 'string' ? body.email.trim().toLowerCase() : '';
  if (!validEmail(email)) return json({ detail: BAD_EMAIL }, 422);

  if (typeof body.website === 'string' && body.website) return json({ status: 'on_list' }, 202);
  // A request with no token at all never gets as far as a counter or a call out.
  if (env.TURNSTILE_SECRET_KEY && (typeof body.turnstile !== 'string' || !body.turnstile)) {
    return json({ detail: "We couldn't confirm you're not a robot. Please try again." }, 403);
  }

  const db = env.DB;
  await schema(db);
  const now = Date.now();
  const client = await clientKey(request, env);
  // The per-visitor counter comes before the bot check: that check is a call to another
  // service for every request, so one visitor could otherwise make us place any number
  // of them. Counted and recorded in one statement: D1 runs it atomically, so a burst of
  // parallel requests can't all read "under the limit" before any of them is written.
  const [, hit] = await db.batch([
    purgeHits(db, now),
    db.prepare('INSERT INTO hits (client, at) SELECT ?1, ?2 WHERE (SELECT COUNT(*) FROM hits WHERE client = ?1) < ?3')
      .bind(client, now, PER_CLIENT),
  ]);
  if (!hit.meta.changes) return json({ detail: 'Too many tries. Please try again later.' }, 429);

  const human = await humanCheck(env, body.turnstile, request);
  if (human === 'refused') return json({ detail: "We couldn't confirm you're not a robot. Please try again." }, 403);
  if (human === 'unavailable') return json({ detail: 'Please try again in a minute.' }, 503);

  const since = new Date(now - WINDOW_MS).toISOString();
  const room = 'SELECT (SELECT COUNT(*) FROM waitlist) < ?1 AND (SELECT COUNT(*) FROM waitlist WHERE created_at >= ?2) < ?3 AS ok';
  // Room first, then the add (which also checks, so a parallel burst can't pass a cap).
  // At a cap everyone gets the same answer, listed or not, so it can't tell who is.
  const [before, added] = await db.batch([
    db.prepare(room).bind(MAX_ENTRIES, since, PER_HOUR),
    db.prepare(`INSERT INTO waitlist (email, created_at) SELECT ?1, ?2
                WHERE (SELECT COUNT(*) FROM waitlist) < ?3
                  AND (SELECT COUNT(*) FROM waitlist WHERE created_at >= ?4) < ?5
                ON CONFLICT (email) DO NOTHING`)
      .bind(email, new Date(now).toISOString(), MAX_ENTRIES, since, PER_HOUR),
  ]);
  const full = () => {
    console.error('waitlist: refusing sign-ups, the list is at its limit (open Admin to import it)');
    return json({ detail: 'The waiting list is full right now. Please try again in a few days.' }, 503);
  };
  if (!before.results[0]?.ok) return full();
  if (!added.meta.changes) {
    // Already listed (the usual answer), or a parallel sign-up took the last place just now.
    const listed = await db.prepare('SELECT 1 FROM waitlist WHERE email = ?').bind(email).first();
    if (!listed) return full();
  }
  return json({ status: 'on_list' }, 202);
}

export async function onRequestGet({ request, env }) {
  if (!authorized(request, env)) return json({ detail: 'Not found' }, 404);
  await schema(env.DB);
  const [, listed] = await env.DB.batch([
    purgeHits(env.DB, Date.now()),
    env.DB.prepare('SELECT email, created_at FROM waitlist ORDER BY created_at LIMIT ?').bind(PAGE),
  ]);
  return json(listed.results, 200);
}

export async function onRequestDelete({ request, env }) {
  if (!authorized(request, env)) return json({ detail: 'Not found' }, 404);
  const body = await smallJson(request, 512 * 1024);
  const emails = Array.isArray(body?.emails) ? body.emails.filter((e) => typeof e === 'string') : null;
  if (!emails || emails.length > MAX_ENTRIES) return json({ detail: 'expected { emails: [...] }' }, 422);
  await schema(env.DB);
  if (emails.length) {
    // One statement however long the list: a batch of one DELETE per address runs into
    // D1's per-request query limit (50 on the free plan) and then removes nothing.
    await env.DB.prepare('DELETE FROM waitlist WHERE email IN (SELECT value FROM json_each(?))')
      .bind(JSON.stringify(emails.map((e) => e.trim().toLowerCase()))).run();
  }
  return json(null, 204);
}
