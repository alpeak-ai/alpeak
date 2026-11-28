You are starting work on the ai_gym_coach repo (branch: master, clean tree).
The product design is committed in DESIGN.md and README.md (commit c6c2cd7) —
read both fully first. DESIGN.md is the contract: every change must stay true
to it (§1: the core is the profile → loops → plan loop; §16: build order).
TASK: scaffold the development workflow so future agent sessions build this app
with quality, cost-efficiency, security, and close-loop testability.
Do NOT write application code — no changes under apps/, services/, packages/.
Deliverables (one commit at the end, standard Mistral Vibe co-author footer, do not push):
1\. The agent contract lives in .vibe/ — agents/ (incl. orchestrator), skills/ (the golden
rules below live in the dev-workflow skill), hooks.toml. Repo root docs stay README.md +
DESIGN.md only.
2\. The dev playbook lives in .vibe/skills/dev-workflow/SKILL.md; review it against this prompt's guidelines and fix drift only, don't rewrite
3\. .vibe/skills/ — project skills, each a SKILL.md with frontmatter
(name, description): design-contract and dev-workflow with full real
content; deterministic-core, plan-diff, adapter-seam, llm-eval,
security-baseline, exercise-db as solid, specific rules.
4\. .vibe/hooks.toml — a pre_tool hook denying destructive commands (rm -rf,
git push --force, git reset --hard, ...); a post_agent hook (match "main") that
runs the quick checks on changed files (lint, unit pytest subset, gitleaks);
a session_start hook injecting a section map of DESIGN.md as context.
5\. .vibe/prompts/build-scaffold.md — save THIS prompt (your first message) as a
reusable project prompt so /build-scaffold works in any future session.
6\. README.md — add a one-paragraph pointer in Quickstart: "How we build this:
see .vibe/ (skills, agents, hooks)." Minimal diff.
Constraints: repo root must be trusted (use /trusted-folders if Vibe asks);
match existing style; no emoji; don't touch app code; verify TOML parses,
YAML is valid, markdown well-formed, and hooks fire on a test turn.
Acceptance: a fresh Vibe session in the repo (trusted root) loads .vibe/ skills + hooks;
/build-scaffold resolves; git log shows exactly one new commit; DESIGN.md and app code untouched.
