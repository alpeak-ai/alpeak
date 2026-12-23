# Dependency licences

Checked 2026-11-28 against `services/api/uv.lock` (extras llm, garmin, db) and
`apps/web/package-lock.json` (production dependencies). Every dependency is
compatible with distributing Alpeak under AGPL-3.0-only.

| Licence | Packages |
| --- | --- |
| MIT, BSD, ISC, Apache-2.0, PSF, 0BSD, MIT-0 | almost all |
| LGPL-3.0-only | psycopg, psycopg-binary (used as a library, unmodified) |
| MPL-2.0 | certifi, @capgo/capacitor-health (unmodified) |
| OFL-1.1 | Bricolage Grotesque font |
| Garmin FIT Protocol Licence | garmin-fit-sdk (optional `garmin` extra, installed from PyPI, not vendored) |

The Android app also links Google's own SDKs, under Google's terms: Play Billing (through
RevenueCat), Firebase Messaging and Play In-App Updates (through @capawesome/capacitor-app-update, MIT).

Re-check when adding a dependency: no GPL-incompatible or "non-commercial" licences.
