// Every link between the site's own pages leads somewhere: the file exists in site/dist and,
// for a #part, the target page has that id. Runs after `node build.mjs` (npm test does both).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const dist = join(dirname(fileURLToPath(import.meta.url)), '..', 'dist');
const pages = readdirSync(dist).filter((f) => f.endsWith('.html'));
const ids = (file) => new Set([...readFileSync(join(dist, file), 'utf8').matchAll(/\sid="([^"]+)"/g)].map((m) => m[1]));

test('the landing page links to its sub-pages', () => {
  for (const f of ['how-it-works.html', 'pricing.html', 'open-source.html']) assert.ok(pages.includes(f), f);
});

for (const page of pages) {
  test(`links on ${page} resolve`, () => {
    const html = readFileSync(join(dist, page), 'utf8');
    for (const [, ref] of html.matchAll(/(?:href|src)="([^"]+)"/g)) {
      if (/^(https?:|mailto:|data:)/.test(ref)) continue;
      const [path, hash] = ref.split('#');
      let file = path.replace(/^\.?\//, '') || (path ? 'index.html' : page);
      if (file === '') file = 'index.html';
      assert.ok(existsSync(join(dist, file)), `${page}: ${ref} -> ${file} is missing`);
      if (hash && file.endsWith('.html')) assert.ok(ids(file).has(hash), `${page}: ${ref} -> no id "${hash}" in ${file}`);
    }
  });
}
