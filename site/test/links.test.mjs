// Every link between the site's own pages leads somewhere: the file exists in site/dist and,
// for a #part, the target page has that id. Runs after `node build.mjs` (npm test does both).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { dirname, join, posix } from 'node:path';
import { fileURLToPath } from 'node:url';

const dist = join(dirname(fileURLToPath(import.meta.url)), '..', 'dist');
// Pages as paths from the site root ("index.html", "fr/pricing.html").
const pages = readdirSync(dist, { recursive: true }).map(String).filter((f) => f.endsWith('.html'));
const read = (file) => readFileSync(join(dist, file), 'utf8');
const ids = (file) => new Set([...read(file).matchAll(/\sid="([^"]+)"/g)].map((m) => m[1]));

test('the landing page links to its sub-pages', () => {
  for (const f of ['how-it-works.html', 'pricing.html', 'self-host.html']) assert.ok(pages.includes(f), f);
});

for (const page of pages) {
  test(`links on ${page} resolve`, () => {
    for (const [, ref] of read(page).matchAll(/(?:href|src)="([^"]+)"/g)) {
      if (/^(https?:|mailto:|data:)/.test(ref)) continue;
      const [path, hash] = ref.split('#');
      // "/x" is from the site root, anything else from the page's own folder.
      let file = path ? posix.normalize(path.startsWith('/') ? path.slice(1) : posix.join(posix.dirname(page), path)) : page;
      if (file === '.' || file === '') file = 'index.html';
      if (file.endsWith('/')) file += 'index.html';
      assert.ok(!file.startsWith('..'), `${page}: ${ref} leaves the site`);
      assert.ok(existsSync(join(dist, file)), `${page}: ${ref} -> ${file} is missing`);
      if (hash && file.endsWith('.html')) assert.ok(ids(file).has(hash), `${page}: ${ref} -> no id "${hash}" in ${file}`);
    }
  });
}

// Each French page mirrors its English twin: same sections and anchors, same scripts, and
// the two name each other, so a link or the EN/FR switch lands on the same place.
for (const fr of pages.filter((p) => p.startsWith('fr/'))) {
  const en = fr.slice(3);
  test(`${fr} mirrors ${en}`, () => {
    assert.ok(pages.includes(en), `${en} is missing`);
    assert.deepEqual([...ids(fr)].sort(), [...ids(en)].sort());
    const scripts = (f) => [...read(f).matchAll(/<script src="([^"]+)"/g)].map((m) => posix.basename(m[1])).filter((s) => s !== 'text.js');
    assert.deepEqual(scripts(fr), scripts(en));
    assert.match(read(fr), /<html lang="fr">/);
    assert.match(read(en), new RegExp(`<link rel="alternate" hreflang="fr" href="${en === 'index.html' ? 'fr/' : fr}">`));
    assert.match(read(fr), new RegExp(`<link rel="alternate" hreflang="en" href="${en === 'index.html' ? '../' : '../' + en}">`));
  });
}
