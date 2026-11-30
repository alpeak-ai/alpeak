# Third-party content

Everything in this repository was made for this project, except what is listed here.
Nothing made by someone else goes in without the project owner's explicit approval, with its licence
checked at the true origin, not just a README label (AGENTS.md rule 10). Media files are
also recorded in `assets.toml`, which CI checks.

Software dependencies (npm, PyPI, Capacitor's native project template) keep their own
licences, listed in their packages; they are not repeated here.

| What | Where | Source | Licence | Obligations | Approved |
|---|---|---|---|---|---|
| Bricolage Grotesque font | `apps/web/public/welcome/bricolage-grotesque.woff2`, and bundled from `@fontsource-variable/bricolage-grotesque` | [ateliertriay/bricolage](https://github.com/ateliertriay/bricolage) | SIL Open Font License 1.1 | Ship the licence with the font ([LICENSES/OFL-1.1.txt](LICENSES/OFL-1.1.txt)); don't sell the font on its own; don't call a modified copy "Bricolage Grotesque" | Thib, Snowfield look, PR #109 (2026-11-27) |
| Exercise facts (names, muscles, equipment, level, force, mechanic) | `packages/exercise-db/seed_exercises.json` | [yuhonas/free-exercise-db](https://github.com/yuhonas/free-exercise-db) | Unlicense (and facts are not copyrightable) | None. Its **pictures and instruction text are not free to use** and must not be added: see [packages/exercise-db/README.md](packages/exercise-db/README.md) | Thib, 2026-11-30 (facts only) |
| GitHub logo (link to the repository) | `apps/web/public/welcome/*.html` (inline icon in the top menu) | [GitHub logo guidelines](https://brand.github.com/foundations/logo) | GitHub trademark; allowed as a button linking to a project | Unmodified, black or white, smaller than our own logo, no implied endorsement | Thib, 2026-11-30 |
