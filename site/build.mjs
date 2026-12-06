// Builds the public site into site/dist from the pages the app already serves, so the
// landing page has one source (apps/web/public). Run: node site/build.mjs
import { cpSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const pub = join(here, '..', 'apps', 'web', 'public');
const out = join(here, 'dist');

rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });

// The landing page becomes the home page, in English at / and in French at /fr/. The app
// isn't public yet, so its "Sign in" link goes (set APP_URL once it is).
const appUrl = process.env.APP_URL || '';
// Cloudflare Turnstile on the sign-up forms when a site key is set at build time (the
// function checks the token once TURNSTILE_SECRET_KEY is set on the Pages project). Without
// it the page has no third-party script at all.
const turnstileKey = process.env.TURNSTILE_SITE_KEY || '';
if (turnstileKey && !/^[\w-]+$/.test(turnstileKey)) throw new Error('TURNSTILE_SITE_KEY looks wrong');
function landingPage(file, signInLabel) {
  let landing = readFileSync(join(pub, 'welcome', file), 'utf8');
  const signIn = new RegExp(`\\s*<a href="/">${signInLabel}</a>`);
  if (!signIn.test(landing)) throw new Error(`${file}: ${signInLabel} link not found`);
  landing = landing.replace(signIn, appUrl ? `\n          <a href="${appUrl}">${signInLabel}</a>` : '');
  const marker = /<!-- turnstile -->/g;
  if ((landing.match(marker) || []).length !== 2) throw new Error(`${file}: turnstile markers not found`);
  if (turnstileKey) {
    landing = landing.replace(marker,
      `<div class="cf-turnstile" data-sitekey="${turnstileKey}" data-appearance="interaction-only" data-size="flexible"></div>`);
    landing = landing.replace('</head>',
      '  <script src="https://challenges.cloudflare.com/turnstile/v0/api.js" async defer></script>\n</head>');
  }
  return landing;
}
writeFileSync(join(out, 'index.html'), landingPage('index.html', 'Sign in'));
cpSync(join(pub, 'welcome', 'bricolage-grotesque.woff2'), join(out, 'bricolage-grotesque.woff2'));
// The sub-pages the landing page links to (shared stylesheet, no forms of their own).
for (const f of ['site.css', 'how-it-works.html', 'pricing.html', 'self-host.html', 'signup.js', 'demo.js', 'nav.js', 'lang.js', 'snow.js', 'season.js']) {
  cpSync(join(pub, 'welcome', f), join(out, f));
}
// The French pages (fr/text.js holds the scripts' French words).
cpSync(join(pub, 'welcome', 'fr'), join(out, 'fr'), { recursive: true });
writeFileSync(join(out, 'fr', 'index.html'), landingPage(join('fr', 'index.html'), 'Se connecter'));

// Privacy policy: linked from the page and given to Garmin's developer program.
let privacy = readFileSync(join(pub, 'privacypolicy.html'), 'utf8');
privacy = privacy.replace('href="/about.html"', 'href="/"');
writeFileSync(join(out, 'privacypolicy.html'), privacy);
// Terms: what a membership costs and how it behaves (linked from the footers).
let terms = readFileSync(join(pub, 'terms.html'), 'utf8');
terms = terms.replace('href="/about.html"', 'href="/"');
writeFileSync(join(out, 'terms.html'), terms);
// Refund policy, English at the root and French in fr/ (payment providers ask for one on the site).
cpSync(join(pub, 'refunds.html'), join(out, 'refunds.html'));
cpSync(join(pub, 'fr', 'refunds.html'), join(out, 'fr', 'refunds.html'));
for (const f of ['icon.svg', 'apple-touch-icon.png', 'icon-192.png']) cpSync(join(pub, f), join(out, f));

// With Turnstile on, its script, check calls and challenge frame come from Cloudflare.
const cf = turnstileKey ? ' https://challenges.cloudflare.com' : '';

// Old in-app addresses land on the home page.
writeFileSync(join(out, '_redirects'), ['/welcome / 301', '/welcome/ / 301', '/about.html / 301', ''].join('\n'));
writeFileSync(join(out, '_headers'), [
  '/*',
  // Self-contained pages: own script file, inline styles, self-hosted font, data: images.
  `  Content-Security-Policy: default-src 'none'; script-src 'self'${cf}; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'${cf}; frame-src${cf || " 'none'"}; manifest-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`,
  '  Strict-Transport-Security: max-age=31536000; includeSubDomains',
  '  X-Content-Type-Options: nosniff',
  '  Referrer-Policy: strict-origin-when-cross-origin',
  '  X-Frame-Options: DENY',
  '  Permissions-Policy: camera=(), microphone=(), geolocation=()',
  '/bricolage-grotesque.woff2',
  '  Cache-Control: public, max-age=31536000, immutable',
  '',
].join('\n'));
console.log(`site built in ${out}`);
