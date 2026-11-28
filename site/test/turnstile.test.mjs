// With TURNSTILE_SECRET_KEY set, a sign-up needs a Turnstile token that Cloudflare accepts.
// Uses Cloudflare's published test secrets: 1x...AA always passes, 2x...AA always fails
// (https://developers.cloudflare.com/turnstile/troubleshooting/testing/). Checking a token
// calls Cloudflare, so those two cases need the internet (CI has it).
import { after, before, test } from 'node:test';
import assert from 'node:assert/strict';
import { startSite, TOKEN } from './server.mjs';

const PASS = '1x0000000000000000000000000000000AA';
const FAIL = '2x0000000000000000000000000000000AA';
const DUMMY = 'XXXX.DUMMY.TOKEN.XXXX';
let pass;
let fail;
let unset;
let elsewhere;
before(async () => {
  // Cloudflare's test secret answers for the host "example.com".
  pass = await startSite({ TURNSTILE_SECRET_KEY: PASS, TURNSTILE_HOSTNAMES: 'example.com' });
  elsewhere = await startSite({ TURNSTILE_SECRET_KEY: PASS, TURNSTILE_HOSTNAMES: 'alpeak.example' });
  fail = await startSite({ TURNSTILE_SECRET_KEY: FAIL });
  unset = await startSite({ TURNSTILE_SECRET_KEY: null });
});
after(() => { pass?.stop(); fail?.stop(); unset?.stop(); elsewhere?.stop(); });

let ip = 0;
const join_ = (site, email, turnstile) => fetch(site.base + '/api/waitlist', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json', 'CF-Connecting-IP': `10.1.0.${++ip}` },
  body: JSON.stringify({ email, website: '', ...(turnstile === undefined ? {} : { turnstile }) }),
});

test('without a token the sign-up is refused, without calling out', async () => {
  const res = await join_(pass, 'no-token@example.com');
  assert.equal(res.status, 403);
  assert.match((await res.json()).detail, /robot/);
  assert.equal((await join_(pass, 'empty@example.com', '')).status, 403);
});

test('a token Cloudflare accepts gets on the list', async () => {
  assert.equal((await join_(pass, 'human@example.com', DUMMY)).status, 202);
});

test('a token issued for another site does not', async () => {
  assert.equal((await join_(elsewhere, 'borrowed@example.com', DUMMY)).status, 403);
});

test('a token Cloudflare rejects does not', async () => {
  assert.equal((await join_(fail, 'robot@example.com', DUMMY)).status, 403);
});

test('a deploy without the Turnstile secret takes no sign-ups, and stores nothing', async () => {
  const res = await join_(unset, 'open@example.com', DUMMY);
  assert.equal(res.status, 503);
  const rows = await (await fetch(unset.base + '/api/waitlist', { headers: { Authorization: `Bearer ${TOKEN}` } })).json();
  assert.deepEqual(rows, []);
});
