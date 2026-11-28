---
name: plan-diff
description: "Load when touching the Plan model, plan mutations, chat-driven edits, or the adaptation loops. The Plan is the one source of truth: versioned, mutated only through typed PlanDiff operations, and applied only if the full safety validator passes (DESIGN.md §2.1, §4, §9)."
---

# Plan & PlanDiff

The Plan is the single source of truth (§2.1, §4): versioned, and every mutation bumps the
version. Shape: `Plan → Block/Mesocycle → Week → Session → Prescription → Actual`, with
session status `planned | synced | done | skipped`.

Standing rules:

- Logging an **Actual is a mutation of the Plan**, not a parallel store (§4).
- Chat edits and adaptation both emit typed **PlanDiff** operations — swap exercise, adjust
  sets, adjust intensity, set status — each carrying rationale and scope (§4). Live in
  `services/api/app/models/diff.py`; apply logic in `app/coach/adaptation.py`.
- Apply protocol (§4): apply the diff to a **copy** → re-run the **full** plan validator →
  persist only if it introduces no new hard violation. The validator is the single verdict.
- Every diff keeps an evidence trail: "why this?" must be answerable from traces (§6).
- Loops emit diffs under the same confidence ladder that gates traits — corroborated input,
  capped change per pass, never whipsaws (§9).
- Calendar and watch render from the Plan; never write plan state anywhere else.
- Tests: random typed diffs must never pass validation while introducing a hard violation;
  version bumps and apply purity are pinned in `services/api/tests/` (offline).
