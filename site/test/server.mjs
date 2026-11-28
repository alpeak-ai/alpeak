// Starts the real Pages site (static files + waitlist function) under `wrangler pages dev`
// with its own local D1 database, for tests that check it from the outside.
//
// Each site gets ports the OS says are free (the page and wrangler's devtools inspector,
// which otherwise defaults to 9229 for every instance), and a test only talks to it once
// wrangler says it is ready on that very port. A random port could collide with another
// site in the same run, and a check that "something answers" then passed against the
// other one: the Turnstile test's "rejects" site was sometimes the "accepts" one (flaky
// 202 instead of 403).
import { spawn } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

export const TOKEN = 'x'.repeat(40);

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = createServer();
    srv.unref();
    srv.on('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

// Local tests run without Turnstile unless they pass its secret (or `null` to leave the
// bot check on with no secret, as a deploy that forgot it would be).
export async function startSite(bindings = {}) {
  if (!('TURNSTILE_SECRET_KEY' in bindings)) bindings = { WAITLIST_BOT_CHECK: 'off', ...bindings };
  const port = await freePort();
  const inspector = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const state = mkdtempSync(join(tmpdir(), 'alpeak-site-'));
  const args = ['pages', 'dev', 'dist', '--port', String(port), '--ip', '127.0.0.1',
    '--inspector-port', String(inspector), '--persist-to', state,
    '--binding', `WAITLIST_SYNC_TOKEN=${TOKEN}`];
  for (const [k, v] of Object.entries(bindings)) if (v !== null) args.push('--binding', `${k}=${v}`);
  const server = spawn(join('node_modules', '.bin', 'wrangler'), args, { stdio: ['ignore', 'pipe', 'pipe'], detached: true });
  let log = '';
  server.stdout.on('data', (d) => { log += d; });
  server.stderr.on('data', (d) => { log += d; });
  const stop = () => {
    try { process.kill(-server.pid, 'SIGTERM'); } catch { /* already gone */ }
    rmSync(state, { recursive: true, force: true });
  };
  for (let i = 0; i < 120; i++) {
    if (server.exitCode !== null) break;
    // Ours, on our port: never another instance that happens to answer there.
    if (log.includes(`Ready on ${base}`)) {
      try { if ((await fetch(base + '/')).ok) return { base, stop, log: () => log }; } catch { /* not up yet */ }
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  stop();
  throw new Error('wrangler pages dev did not start:\n' + log);
}
