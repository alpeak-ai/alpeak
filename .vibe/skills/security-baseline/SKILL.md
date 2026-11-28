---
name: security-baseline
description: "Load before touching auth, secrets, data locality, deployment, or anything handling user data. Baseline: APP_TOKEN fail-closed, secrets server-side only and never in git/logs/prompts, device-max/server-minimum locality, gitleaks + dependency audits, destructive commands denied by hook (DESIGN.md §6, §14, §15; `dev-workflow` §7)."
---

# Security baseline

- **Auth**: `APP_TOKEN` is fail-closed — set before the API is exposed beyond localhost;
  open only on localhost when unset. DB port never exposed; TLS via Coolify in deploy
  (§14). `user_id` on every row; auth behind the `AuthProvider` seam for the later SaaS step.
- **Secrets**: server-side only, never on device, never in git, logs, prompts, or
  `export_session` output (the export tool redacts). Agents never read or write `.env` —
  the user edits it (template `services/api/.env.example`). `.gitignore` covers `.env`,
  `data/`, Garmin tokenstores. SaaS later adds per-user encrypted secrets at rest (§14).
- **Data locality** (§6, §15): raw on-device health data stays on the phone; raw provider
  payloads stay in the provider's cloud; the server stores only the normalized observation
  subset with a named consumer. Store compliance: health data never used for advertising or
  sold; purpose strings, HealthKit entitlement, Play data-safety declarations, privacy
  labels. GDPR at SaaS time: Art. 9 handling, EU hosting, consent, cascade delete + export.
- **Mechanical enforcement**: the `pre_tool` hook in `.vibe/hooks.toml` denies destructive
  commands (`rm -rf`, `git push --force`, `git reset --hard`, …); the `post_agent` hook runs
  gitleaks + lint + offline tests on changed files; CI adds `pip-audit` and `npm audit`
  (`dev-workflow` §5, §7).
- The coach is not a medical device; pain triage nudges caution only (§15).
