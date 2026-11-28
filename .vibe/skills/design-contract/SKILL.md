---
name: design-contract
description: "Load at the start of any task that changes product behavior. DESIGN.md is the contract: quote the relevant section, list the invariants it must preserve, and pin them with tests before implementing. Covers who may edit DESIGN.md, the §1 core (profile → loops → plan), the §16 build order, and what to do when reality diverges from the design."
---

# Design contract

`DESIGN.md` at the repo root is the single product contract: the end state of the app, with
decisions stated as facts. It is read-only for normal build sessions — only architect
sessions edit it, and only when reality diverges from it. Process rules live in the
`dev-workflow` skill; this skill is the working method.

## Method for every task

1. **Quote the section.** Before writing code, name the `DESIGN.md` section(s) the task
   implements and quote the lines that bind it.
2. **List the invariants.** Write down the invariants that must hold after your change.
3. **Pin them with tests first.** Tests that pin those invariants are written before the
   implementation (`dev-workflow` §1).
4. **Implement, then commit with the section named** in the commit message
   (`dev-workflow` §10).

## The core (judge every feature against it)

`DESIGN.md` §1: the product is the loop, not a screen — the AthleteProfile (§5) and the
adaptation loops (§9) are the heart; chat, calendar, and watch sync are surfaces around
them. A feature is in scope only if it gives the profile better evidence or acts on its
output better. If a task does not serve the profile → loops → plan loop, push back.

## Standing invariants (quick reference)

- One source of truth: the versioned, diffable **Plan** (§2.1, §4).
- The LLM proposes; a deterministic validator disposes — the model never computes numbers
  (§2.2, §10).
- Ask for intent, infer capacity; low confidence ⇒ ask, don't act (§2.4–2.5, §5).
- Manual entries win over device inference (§2.6).
- Device-max / server-minimum data locality (§2.7, §6).
- `IntegrationAdapter`, `LLMGateway`, `MemoryStore` are seams; the core never sees provider
  payloads (§2.8).
- Offline-degradable: view-only plus queued manual logs, manual wins on reconnect
  (§2.9, §13).
- Cost observable from day one: per-request metering, hard monthly cap, kill-switch to the
  deterministic coach (§2.10, §8).
- One user per account, but no single-tenant assumptions: `user_id` on every row (§1, §14).

## Build order

Follow `DESIGN.md` §16 in order — one step at a time, each green, parallelize within a step
never across steps: (1) tenant/auth seam + repository + `APP_TOKEN`, (2) Garmin both
directions + timeline, (3) plan + validator + planner + calendar + logging, (4) chat spine
+ LLM-only chat spine, (5) profile v1, (6) the loops, (7) LLM synthesis + Knowledge
Packs, (8) Capacitor shell + store compliance, (9) SaaS-ization.

## When reality diverges

If the code or the product must diverge from `DESIGN.md`, do not silently violate it and do
not silently edit it: state the conflict explicitly, propose the `DESIGN.md` change to the
user (architect decision), and keep the working code consistent with the current contract
until the contract changes.
