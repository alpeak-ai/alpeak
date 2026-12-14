# Blind user review

Whoever built a screen reads it through what they know about how it works. A line like
"This workout is still on it." makes sense to its author, who knows the app keeps a
workout on a day the person marked as away until they move it. To the person holding the
phone it means nothing. Rules about plain words don't catch this, because the author
checks the screen against their own understanding.

So every change to what people see gets a **blind** reviewer: someone (a person, or a
fresh AI agent) who sees only phone screenshots and one line of real-life situation.
No code, no pull request text, no feature names, no file names.

## When

Before a pull request that changes a screen, its copy or its styles is handed over for
merge (AGENTS.md rule 14). CI's `User review` check fails a pull request that changes
`apps/web/src` screens/styles/text or the server's translated text without the section
below in its description.

## How

1. **Screenshots.** Phone size (e.g. 390×844), of each step of the real flow: before,
   after each tap, the result. Both languages when the copy changed, light or dark as it
   ships. Crop nothing: the reviewer judges the whole screen.
2. **Situation.** One line, from the person's life, not from the feature:
   "You told the app you're travelling 19–27 Dec. On Monday you open it and tap
   Saturday 19." Never "you're testing the away-day sheet".
3. **Brief.** `python3 scripts/user_review.py prompt --situation "…" shot1.png shot2.png`
   copies the screenshots under neutral names (`screen-1.png`, …) and prints the brief.
4. **Reviewer.** Give the brief, and nothing else, to someone who hasn't seen the work. A
   coding agent starts a fresh subagent with the brief as its whole prompt (never a fork
   of its own session, never one that has read the code). The reviewer answers per screen:
   what is this telling me, what would I do next, what confuses me, which words wouldn't a
   normal person use, what's missing; then lists problems as BLOCKS / CONFUSES / NIT.
5. **Act on it.** Every BLOCKS and CONFUSES is fixed, or raised with the owner. After a
   fix, new screenshots go to a **new** reviewer (the old one has learnt the screen).
   NITs are fixed when they're cheap.
6. **Report.** Add the section to the pull request description, and the verdict line to
   the merge request to the owner.

## The section

```markdown
## User review

Situation: You told the app you're travelling 19–27 Dec. On Monday you open it and tap Saturday 19.
Screens: 3 (phone, EN + FR)
Found: "This workout is still on it." (CONFUSES): reworded to "Full body is still planned here."; second review clear.
Verdict: fixed
```

- `Verdict: clear`: the first review found nothing that BLOCKS or CONFUSES.
- `Verdict: fixed`: it did, everything was fixed and a fresh review is clear.
- `Verdict: raised`: something is left for the owner to decide; add a `Raised:` line
  saying what.
- `Not needed: <why>` instead of the lines above, only when nothing on screen changes
  (e.g. a renamed prop). Reviewers of the pull request will check that claim.
