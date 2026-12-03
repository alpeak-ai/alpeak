// Runs the real Pages site (static files + waitlist function) under `wrangler pages dev`,
// with a local D1 database, and checks it from the outside like a browser and the app do.
// The tests share one database and run in order; the last one fills the hourly cap.
import { after, before, test } from 'node:test';
import assert from 'node:assert/strict';
import { startSite, TOKEN } from './server.mjs';

let BASE;
let site;
before(async () => { site = await startSite(); BASE = site.base; });
after(() => site?.stop());

let ip = 0;
const nextIp = () => { ip += 1; return `10.0.${ip >> 8}.${ip & 255}`; };
const join_ = (email, extra = {}, client = nextIp()) => fetch(BASE + '/api/waitlist', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json', 'CF-Connecting-IP': client },
  body: JSON.stringify({ email, website: '', ...extra }),
});
const app = (method, body) => fetch(BASE + '/api/waitlist', {
  method,
  headers: { Authorization: `Bearer ${TOKEN}`, 'Content-Type': 'application/json' },
  body: body && JSON.stringify(body),
});

test('the landing page, privacy policy and old addresses are served', async () => {
  const home = await (await fetch(BASE + '/')).text();
  assert.match(home, /A coach that keeps up <em>with your life/);
  assert.doesNotMatch(home, />Sign in</, 'the app is not public, so no Sign in link');
  const privacy = await fetch(BASE + '/privacypolicy.html');
  assert.equal(privacy.status, 200);
  assert.match(await privacy.text(), /Alpeak privacy policy/);
  const terms = await fetch(BASE + '/terms.html');
  assert.equal(terms.status, 200);
  assert.match(await terms.text(), /Alpeak terms/);
  const old = await fetch(BASE + '/welcome/', { redirect: 'manual' });
  assert.equal(old.status, 301);
});

test('pages run under a strict policy: no inline script, scripts from the site only', async () => {
  const res = await fetch(BASE + '/');
  const csp = res.headers.get('content-security-policy') ?? '';
  assert.match(csp, /default-src 'none'/);
  assert.match(csp, /script-src 'self'(;|$)/);
  assert.match(csp, /frame-ancestors 'none'/);
  assert.match(res.headers.get('strict-transport-security') ?? '', /max-age=\d+/);
  const home = await res.text();
  assert.doesNotMatch(home, /<script(?![^>]*\ssrc=)[^>]*>/, 'an inline script would be blocked by script-src');
  assert.match(home, /<script src="signup.js"><\/script>/);
  const js = await fetch(BASE + '/signup.js');
  assert.equal(js.status, 200);
  assert.match(await js.text(), /fetch\('\/api\/waitlist'/);
  assert.match(home, /<script src="demo.js"><\/script>/);
  assert.equal((await fetch(BASE + '/demo.js')).status, 200);
  assert.match(home, /<script src="nav.js"><\/script>/);
  assert.equal((await fetch(BASE + '/nav.js')).status, 200);
});

test('anyone can join once, and the answer never tells who is listed', async () => {
  const first = await join_('  Ana@Example.com ');
  const again = await join_('ana@example.com');
  assert.equal(first.status, 202);
  assert.equal(again.status, 202);
  assert.deepEqual(await first.json(), await again.json());
  const rows = await (await app('GET')).json();
  assert.deepEqual(rows.map((r) => r.email), ['ana@example.com']);
});

test('bad addresses are refused, bots are dropped quietly', async () => {
  for (const bad of ['not-an-email', '=HYPERLINK("x")@a.bc', '+cmd@a.bc', '-x@a.bc', '<svg/onload=alert(1)>@a.bc',
    'a/b@example.com', 'a b@example.com', 'x'.repeat(250) + '@ex.com']) {
    assert.equal((await join_(bad)).status, 422, bad);
  }
  assert.equal((await join_('ana.b+gym@example.co.uk')).status, 202);
  assert.equal((await join_('bot@example.com', { website: 'spam.example' })).status, 202);
  const rows = await (await app('GET')).json();
  assert.ok(!rows.some((r) => r.email === 'bot@example.com'));
});

test('one client can only try a few times an hour', async () => {
  const codes = [];
  for (let i = 0; i < 6; i++) codes.push((await join_(`flood${i}@example.com`, {}, '10.9.9.9')).status);
  assert.deepEqual(codes, [202, 202, 202, 202, 202, 429]);
});

test('only the app, with its token, can read or remove the list', async () => {
  assert.equal((await fetch(BASE + '/api/waitlist')).status, 404);
  const wrong = await fetch(BASE + '/api/waitlist', { headers: { Authorization: 'Bearer ' + 'y'.repeat(40) } });
  assert.equal(wrong.status, 404);
  await join_('ben@example.com');
  assert.equal((await app('DELETE', { emails: ['ana@example.com', 'BEN@example.com'] })).status, 204);
  const left = (await (await app('GET')).json()).map((r) => r.email);
  assert.ok(!left.includes('ana@example.com') && !left.includes('ben@example.com'));
});

test('a parallel burst from one client still gets only five tries', async () => {
  const codes = await Promise.all(Array.from({ length: 20 }, (_, i) => join_(`burst${i}@example.com`, {}, '10.8.8.8')
    .then((r) => r.status)));
  assert.equal(codes.filter((c) => c === 202).length, 5);
  assert.equal(codes.filter((c) => c === 429).length, 15);
});

test('one IPv6 /64 counts as one client', async () => {
  const codes = [];
  for (let i = 1; i <= 6; i++) codes.push((await join_(`six${i}@example.com`, {}, `2001:db8:aa:1::${i}`)).status);
  assert.deepEqual(codes, [202, 202, 202, 202, 202, 429]);
  assert.equal((await join_('seven@example.com', {}, '2001:0db8:00aa:0001:ffff::1')).status, 429, 'same /64, written longer');
  assert.equal((await join_('eight@example.com', {}, '2001:db8:aa:2::1')).status, 202, 'next /64 is someone else');
});

test('only small JSON bodies are read', async () => {
  const post = (body, type = 'application/json') => fetch(BASE + '/api/waitlist', {
    method: 'POST', headers: { 'Content-Type': type, 'CF-Connecting-IP': nextIp() }, body,
  });
  assert.equal((await post(JSON.stringify({ email: 'big@example.com', website: '', pad: 'x'.repeat(2000) }))).status, 422);
  assert.equal((await post(JSON.stringify({ email: 'form@example.com' }), 'text/plain')).status, 422);
  assert.equal((await post('{not json')).status, 422);
  // No Content-Length (chunked): still cut off at 1 KB, not read whole.
  const chunked = (text) => fetch(BASE + '/api/waitlist', {
    method: 'POST', duplex: 'half', headers: { 'Content-Type': 'application/json', 'CF-Connecting-IP': nextIp() },
    body: new ReadableStream({ start(c) { c.enqueue(new TextEncoder().encode(text)); c.close(); } }),
  });
  assert.equal((await chunked(JSON.stringify({ email: 'chunk@example.com', website: '', pad: 'x'.repeat(5000) }))).status, 422);
  assert.equal((await chunked(JSON.stringify({ email: 'chunk@example.com', website: '' }))).status, 202);
});

test('the app removes a long list in one go', async () => {
  const emails = [];
  for (let i = 0; i < 80; i++) {
    const email = `bulk${i}@example.com`;
    assert.equal((await join_(email)).status, 202);
    emails.push(email);
  }
  const listed = (await (await app('GET')).json()).map((r) => r.email);
  assert.ok(emails.every((e) => listed.includes(e)));
  assert.equal((await app('DELETE', { emails })).status, 204);
  const left = (await (await app('GET')).json()).map((r) => r.email);
  assert.ok(!left.some((e) => e.startsWith('bulk')));
});

test('past the hourly cap the page says the list is full, to everyone, listed or not', async () => {
  // Fill to 300 new addresses this hour (the earlier tests used some), then one more.
  let code = 202;
  let n = 0;
  while (code === 202 && n < 400) code = (await join_(`fill${n++}@example.com`)).status;
  assert.equal(code, 503);
  assert.ok(n > 150, `refused after only ${n}`);
  const res = await join_('latecomer@example.com');
  assert.equal(res.status, 503);
  const late = await res.json();
  assert.match(late.detail, /full/);
  const listed = await join_('fill0@example.com');
  assert.equal(listed.status, 503, 'a listed address gets the same answer, so the cap tells nothing');
  assert.deepEqual(await listed.json(), late);
});
