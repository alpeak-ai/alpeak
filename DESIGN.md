# AI Gym Coach — Design

> Single design document. Describes what the app **is** — the end state, not its history.
> Implementation notes live in code; decisions live here as facts, not meeting minutes.
> When the design is refined, weave it into the relevant section — never append dated
> addenda — so this file stays one coherent design, not a list of discussed topics.
> The build/dev workflow (process, testing, CI, agent rules) is **not** here: it lives in
> `.vibe/` (skills + agents + hooks), starting at the `dev-workflow` skill.
>
> **Note:** This is a PoC, not a released product. There is no migration to plan; the design
> evolves as we build.

---

## 1. What this is

An **AI-powered strength coach**. You talk to it; it asks what matters; it builds,
maintains, and adapts a periodized training plan; it syncs that plan with your watch and
learns from what you actually do.

**The core of the product is the loop, not any single screen.** The coach continuously
builds a governed model of you — physical *and* mental state — and continuously matches
the training plan to that model and your goal. The AthleteProfile (§5) and the adaptation
loops (§9) are the heart of the app; chat, calendar, and watch sync are surfaces around
them. Every feature is judged by whether it gives the profile better evidence or acts on
its output better.

- **One user per account, tenant-agnostic core.** v1 is self-hosted for one person
  (`SINGLE_USER_ID`), but the codebase carries no single-tenant assumptions (`user_id` on
  every row, auth and secrets behind interfaces), so the same code later runs as a
  multi-tenant B2C SaaS (§14). Coaches managing multiple athletes are an explicit
  **non-goal**.
- **Strength-first.** Other disciplines are out of scope until strength works end to end.
- **Science-based.** Progressive overload, autoregulation, volume landmarks, deloads are
  enforced by deterministic code, not by prompting vibes.
- **The coach is a long-lived model of the athlete.** It never stops ingesting evidence,
  and its beliefs about you are explicit, cited, confidence-scored, and always editable.

## 2. Principles

1. **One source of truth: the Plan.** A versioned, diffable document. Calendar and Garmin
   render from it; every change is a previewable diff.
2. **The LLM proposes; a deterministic validator disposes.** The model reasons, phrases,
   and drafts structured changes. It never computes or invents numbers; the planner and
   the safety validator own all numeric invariants.
3. **Sense → Model → Decide → Act.** Continuous perception feeds a living **AthleteProfile**;
   every decision (onboarding, planning, adaptation) consumes that profile.
4. **Ask for intent, infer capacity.** Goals, risk tolerance, preferences, safety, age,
   sex, and lifetime history are *declared*. Frequency, loads, volume tolerance, recovery,
   consistency are *inferred* from evidence — then confirmed, never assumed. Every
   question the coach asks must be one the data genuinely cannot answer.
5. **Evidence over inference, inference over questioning.** Facts carry provenance,
   confidence, and recency. Low confidence ⇒ ask, don't act.
6. **Manual entries win.** What the user logs by hand and says by mouth always overrides
   device inference for the same fact.
7. **Device-max / server-minimum data locality.** Raw on-device health data stays on the
   phone; raw provider data stays in the provider's cloud. The server receives only the
   minimal normalized subset its extractors consume (§6).
8. **Everything swappable.** `IntegrationAdapter`, `LLMGateway`, `Repository`/`MemoryStore`
   are seams. Providers slot in as implementations; the core never sees provider payloads.
9. **Offline-degradable.** Offline is view-only except queued manual logs: cached plan,
   read-only calendar, local log queue reconciled manual-wins on reconnect (§13). Without
   an LLM key, **chat is unavailable** (`POST /chat` → 503 `no_llm_key`; `LLMGateway` refuses
   keyless calls — there is no stub and no deterministic coach), and the UI shows an explicit
   "chat unavailable" state and pauses the composer; the live-LLM coach needs network + key.
10. **Cost is observable from day one.** Every LLM call is metered per request, per user
    (`GET /usage`, shown under You › Settings), with a hard monthly budget cap; at the cap,
    `POST /chat` returns 429 budget-reached and chat pauses (non-chat features keep working).
11. **Build around the profile → plan loop.** The profile and the adaptation loops are the
    product; every surface exists to feed them better evidence or to act on their output.

## 3. Architecture

```
┌────────────────────────────────────────────────────────────────┐
│  APP (web PWA; Capacitor store wrapper planned — §16 step 8)   │
│   Chat · Calendar/plan view · session logging · readiness entry │
│   "What the coach knows about me" (planned) · offline shell     │
│   Device store: raw on-device health data, queued logs, plan    │
│   cache · NO secrets                                            │
└──────────────────────────────┬─────────────────────────────────┘
               │ REST (WS later)                   │
┌──────────────────────────────▼─────────────────────────────────┐
│  CORE API (FastAPI)                                             │
│   Chat orchestration · Plan service (versioned) · Profile engine│
│   Ingestion · Sync · Cost meter · in-process background scheduler│
└──────────────┬───────────────────────┬──────────────────┬──────┘
       ┌──────▼───────┐        ┌──────▼──────┐      ┌──────▼──────────┐
       │ AI ENGINE    │        │ DATA        │      │ ADAPTERS        │
       │ Planner ·    │        │ Postgres    │      │ Garmin push/pull│
       │ Safety ·     │        │ (deploy) ·  │      │ on-device health│
       │ Profile · LLM│        │ SQLite (dev)│      │ (HealthKit/     │
       │ gateway      │        │ memory      │      │  Connect) —    │
       └──────────────┘        │ (tests)     │      │  seam, planned  │
                               └─────────────┘      └─────────────────┘
```

The system is a control loop — and this loop is the core of the product:

```
S sources (Garmin, logs, readiness, chat)
  → E Feature extraction (deterministic, pure functions)
    → M AthleteProfile (declared + inferred + state traits)
      → D Decisions: onboarding · planner · short/medium/long loops
        → A Actions: plan diffs · nudges · swappable sync
          → S (behaviour feeds back)
```

Concretely today: `services/api` (FastAPI) wires the seams in `app/container.py`; the web
PWA is `apps/web` (React + Vite). Background work runs as an **in-process asyncio scheduler**
inside the API (`app/scheduler.py`, started in the FastAPI lifespan): a daily ~6am Garmin
pull (last 3 days) folded into plans as Actuals with a version check, then crystallization,
a post-pull review message, and an "analysis done" message — all posted to the one main
chat conversation (`app/coach/feed.py`, exposed as `GET /chat/messages`) so the chat UI
shows them. Manual pulls happen on demand (`POST /sync/garmin/pull`, `POST
/sync/garmin/ingest`) and post the same analysis-done message.

## 4. The Plan (central artifact)

```
Plan                         versioned; every mutation bumps version
 └─ Block / Mesocycle        goal, weeks, progression model, deload cadence
     └─ Week                 volume/intensity targets
         └─ Session          date, focus, status: planned|synced|done|skipped
             └─ Prescription exercise, sets×reps or sets×seconds (timed work),
                                 %1RM/RPE, tempo, rest (+ a coach-stated rest),
                                 progression rule, superset/circuit group
                 └─ Actual      performed sets/reps/weight/RPE/duration + source
```

- Logging an Actual is a **mutation of the Plan**, not a parallel store.
- Chat edits and adaptation both emit typed **PlanDiff** operations (swap exercise,
  adjust sets, adjust intensity, set status, add/move session, and `set_exercises`: a
  session's full new exercise list), each with rationale and scope.
- Applying a diff means: apply to a copy → re-run the full plan validator → persist only
  if it introduces no new hard violation. The validator is the single verdict. All writes
  go through the one plan service (`app/coach/plan_service.py`), which additionally does a
  compare-and-set on the plan version — a concurrent writer (chat / scheduler / manual log)
  is refused with 409 instead of clobbered.
- REST surface: `GET /plans`, `GET /plans/{id}`, `POST /plans/{id}/slide`,
  `GET /plans/{id}/report`, session `log` / `status` / `reschedule` under
  `/plans/{id}/sessions/{sid}/…`, `POST /plans/{id}/adapt/preview|apply`, `POST /crystallize`,
  `GET /learnings`.

## 5. The AthleteProfile

The profile is the **Model** in the control loop, the shared input to everything — and the
core asset of the product (§1). It is an assembled view over versioned **traits** — small
typed facts with governance (implemented in `app/coach/profile.py` — `TraitGovernor`,
`AthleteProfile`, `ProfileService`):

```
ProfileTrait
  key          e.g. "experience_level", "e1rm:hinge", "hrv_baseline_ms"
  value
  source       declared | inferred_activity | inferred_health | inferred_chat | derived
  confidence   0..1
  evidence     observation/session/message references it was drawn from
  first_seen / last_seen
  half_life    none | days (recency decay toward stale)
  status       candidate → active → stale | superseded | rejected
```

**Confidence ladder** (shared by every trait and the profile as a whole):

| Status | Meaning | Effect |
|---|---|---|
| candidate | observed once / low signal | shown as "I think…", never drives planning |
| active | corroborated (≥N observations / ≥T days, consistent) | may drive planning; shown as "I know…" |
| stale | not corroborated within its half-life | decays toward candidate; prompts re-measurement |
| rejected | user corrected it | suppressed; kept as a label for the inference rules |

Three faces, all traits:

- **Declared** — goals, target events, preferences, safety constraints, injuries,
  **age, sex, lifetime/athletic history** (prior disciplines, milestones, long breaks).
  No wearable can see decades; the person declares them. Age and sex are declared, never
  inferred; they contextualize priors and safety but never override measured data.
- **Inferred** — training age, typical frequency, session length, equipment access,
  volume tolerance, preferred equipment, avoided exercises, HRV/RHR/sleep baselines,
  recovery spacing. Inferred from observations **the user generated outside the plan's
  prescriptions where possible** (self-directed sessions, deviations, substitutions) so
  the system doesn't congratulate itself by matching its own output. Where only
  plan-compliance data exists, the trait carries lower confidence.
- **State** — current condition: e1RM trend, acute:chronic load, readiness today,
  days since training / detraining flag, trailing adherence.
- **Mental state** — stress, motivation, mood, sleep quality, life load: self-reported
  (declared) or synthesized from chat as nuance traits under the same governance
  (source/confidence/evidence, never numeric). Consumers: short loop (today's readiness),
  medium loop (volume/intensity easing under high load), nudges. The coach is not a
  therapist or medical device — mental-state traits steer training load and tone, never
  diagnosis.

Trait ownership of numbers is strict: **deterministic extractors own all numeric
features** (e1RM, baselines, load metrics — `app/coach/extractors.py`). An LLM synthesis
pass may propose *nuance* traits (preferences, phrased narrative) from a token-budgeted
bundle of features + recent chat, but numeric-key proposals that disagree with the
extractor are rejected, unknown keys are dropped. Synthesis runs periodically (onboarding
backfill, weekly, on strong signals) — never per chat turn.

**The profile is continuous, never static.** Traits are persisted — one governed row per
`(user_id, key)` on the `Repository` seam (`list_traits` / `save_trait`) — and the profile
is rebuilt incrementally on *every* input that contributes to it: the bounded backfill on
connect (the first backfill is just another input — it starts building the profile like
anything else), each incremental pull, each chat message (conversation analysis →
`ProfileRefiner`), each logged workout (manual logs become observations; manual wins),
readiness self-reports. There is no "no profile yet" state: the assembled profile is
always partial and always current, and asking for it returns exactly what is known so far
(chat context prefix, the `get_profile` / `explain` tools, and `GET /profile` for the
profile screen). Rejected/superseded traits stay suppressed across rebuilds — re-derived
evidence never resurrects them.

**Core derived features (v1 catalog — every trait names its consumer):**

| Feature | Derivation (textbook, offline) | Consumer |
|---|---|---|
| e1RM per movement pattern | Epley/Brzycki mean over qualifying sets (reps ≤ 10, RIR known); per-exercise override only with rich data | planner loads, medium loop |
| session load, weekly load, monotony, strain | sRPE models (Foster) | medium loop, ACWR |
| ACWR | EWMA(7)/EWMA(28) of session load | medium loop, safety |
| HRV/RHR readiness | lnRMSSD 7-day mean vs 28-day baseline, in baseline-SD units | short + medium loop |
| readiness today | health z-scores + the user's daily self-report | short loop |
| detraining flag | days since last strength session vs bands + load trend | onboarding, planner ramp |
| adherence / consistency | completed vs planned; gap histogram; weekday pattern | medium loop, nudges |
| volume tolerance | p90 sets/session and weekly sets/muscle while RPE stable (confidence-discounted — see above) | planner |
| revealed preferences | equipment share, skipped/substituted movements | planner shortlists |
| training frequency + days | sessions/week and the usual weekdays over the last 12 weeks (empty weeks count) | planner (session count when undeclared; schedules on those days when recovery allows) |
| consistency | share of the last 12 weeks with ≥1 session | medium loop, coach |
| weekly sets per movement pattern | avg hard sets/week for squat, hinge, lunge, push, pull, core, carry, isolation; main patterns under 1 set/week for a regular lifter → `undertrained_patterns` | planner baseline, coach |
| usual lifts | top 5 exercises by sessions (≥ 2) in the window | planner shortlists, coach |
| endurance base | runs/week, weekly running minutes, longest run (8 weeks) | coach toward endurance goals |

**One fact, one key.** Per-exercise counts, exercise-variety counts and muscle-group
tallies are raw data, never traits: the coach reads them through `get_training_history`.
Every writer (extractors, the data suggestion pass, the chat analyzer, the profile screen)
stores under canonical keys (`app.models.canonical_trait`: e.g. any "preferred/workout/
training days" is `primary_training_days`), and each profile rebuild folds stored aliases
into the canonical key, keeping the declared/confirmed row, else the measured one, else
the LLM's.

### Structured profile

The trait store is the evidence; a **fixed schema** on top of it is what the coach, the
planner's inputs and the You tab read (`app/models/structured_profile.py`, projected in
`app/coach/structured_profile.py`, served as `structured` on `GET /profile` and in the
`get_profile` tool, rendered as the coach's "What I know about you" prefix). Every field
carries its value, its **source** (`declared` / `measured` / `inferred` / `default` /
`unknown` = "Not known yet") and the trait key a correction is written to. Precedence is the
store's "manual wins" ladder: a declared or confirmed trait, then the intake answer, then a
measured trait, then a chat inference. Unanswered steerable fields are listed in `unknown`
for a one-tap answer.

| Category | Fields | Source |
|---|---|---|
| Goals | primary, secondary, target event | declared |
| Schedule | days/week, usual weekdays, session minutes, weekly events (`recurring_events`; one-offs live on the plan, §9) | declared, else measured |
| Equipment | gym preset (full gym, home gym, dumbbells only, bodyweight only, travel, custom), **available**, **preferred**, **never** | declared; available also measured |
| Exercises | **liked**, **disliked**, **never**, **comfort zone** | declared; comfort zone derived |
| Capabilities | experience level, e1RM per pattern; per-family rung, best reps/e1RM, trend, confidence (capability model, below) | declared + measured |
| Body & health | age, sex, body mass, injuries (durable), soreness (dated), limitations | declared |
| Recovery | HRV, RHR, sleep baselines, readiness, life load | measured + check-in |
| Training history | sessions/week, weekly sets per pattern, undertrained patterns, consistency, activity mix, endurance base, races, background | measured |
| Coaching style | how hard to push, novelty appetite, explanation depth: `low` / `moderate` / `high` | declared, default `moderate` |

**Three tiers** for equipment and exercises. *Preferred* ranks first, *available* is the
hard filter, *never* is a hard exclusion — for the planner, every exercise the coach picks,
`find_exercises` and every substitute, even when asked by name. A never is set only when the
athlete says so in so many words ("no barbells ever", "never give me burpees"; the chat
refiner and the You tab), is declared-only (an inferred value under a never key is
ignored), and is taken off only on the profile screen. "I prefer dumbbells over barbells"
is a preference, never a never. A never entry rules out every exercise whose name contains
it ("squat" rules out every squat). *Disliked* exercises stay out of automatic picks; the
coach uses them only when the athlete asks. The **comfort zone** is derived, never asked:
the exercises done in ≥ 3 sessions over the last 26 weeks. It tells the coach when a pick
steps outside what the athlete knows, so stretching is deliberate.

**Capability model** (`app/coach/capability.py`, builds on the history above). The
catalog's skill exercises sit on 14 hand-curated ladders, one per movement family, each an
ordered list of rungs (vertical pull: scapular pull-up → band-assisted → chin-up → pull-up →
weighted / rope climb → archer / muscle-up → one-arm chin-up; also bodyweight row, push-up,
dip, overhead press, bench press, squat, single-leg squat, hinge, Olympic lifts, Nordic-style
hamstring curl, anti-extension core, leg raise, loaded carry). Per family the profile holds
the athlete's rung: **measured** (`capability_rungs`, the highest rung done in ≥ 2 sessions
over the last 12 weeks, else the past year's one rung down; best reps or e1RM on it, the
12-month trend, sessions) or **declared** in so many words (`declared_capabilities`: "I can
do 10 pull-ups", "I can't do a pull-up yet" = one rung below; it wins). A family with
neither is **unknown**: the coach asks once before giving a skill from it, and meanwhile the
experience level's entry rung applies. On loaded families what they do only raises the
entry rung (dumbbells by choice are not a limit); on bodyweight skills a band on the
pull-up says what they can do, whatever the experience word. A beginner's entry rung on the
bodyweight pushing families is the easiest one (incline push-ups, bench dips): many people
starting out can't do ten floor push-ups, and a guess should err towards a first workout
they can finish. While the rung is a guess, bodyweight work asks for 5–10 reps whatever the
goal's band (`dose.guessed_level.v1`), and every bodyweight exercise on a ladder carries the
step easier and the step harder the athlete can do with their kit (`easier` / `harder`,
shown as "Too hard? Try …"). The first logged workout corrects the guess
(`progression.first_log_rung.v1`, `app/coach/calibration.py`): missing the bottom of the
range moves the same exercise in the workouts ahead a step down (or, on the easiest step,
starts the target at what they did); clearing the top at RPE 7 or less moves it a step up.
Someone new to training keeps an extra rep in the tank for the first two weeks
(`effort.beginner_start.v1`; the age rules' easy weeks don't stack on it). Whatever day
onboarding ends, the first workout is the plan's opener, not the template that falls on
that weekday.

Kit beyond the equipment kind is part of the catalog: `Exercise.needs` (a pull-up bar, a
bench, a box, a sled, a ball, bands, rings, plates, strongman kit), set by
`packages/exercise-db/enrich_full.py` because free-exercise-db files much of it under "body
only". A gym (machines or cables) has every kit; at home only what the athlete says they
have (Profile → Equipment: pull-up bar, bench; a barbell set-up brings a bench and plates), and
a known pull-up level says there's a bar. Someone new to training gets no jumps, Olympic or
strongman lifts in automatic picks (`selection.beginner_basics.v1`).

The rule every pick follows (planner, `find_exercises`, the coach's session edits, ad hoc
sessions, substitutes): at or below the rung is fine; **one rung up is a stretch**, flagged
to the coach with "say it's a step up and why"; two rungs up only when the athlete named
that exercise in their recent messages; three or more never (the coach offers the next
rung). A substitute is never a higher rung of the same family. The coaching style's push
sets how often: `low` holds stretches back unless asked; the planner adds one stretch per
block at `moderate`, two at `high`, only in a family the athlete owns (measured or declared,
≥ 8 reps over ≥ 3 sessions), and never in a ramp block; the stretch takes its pattern's
slot all block with a "Stretch: one rung up" note. Exercises on no ladder keep the old gate
(catalog expert-level skills only for advanced lifters, or when the rungs read advanced).
The rungs also feed `experience_band` when the athlete never stated one. The plan is built for
the onboarding answer or the training record, whichever shows more: a year or more of
steady training on record (≥ 48 weeks at ≥ 3 sessions a week) reads as advanced, and a
record only ever raises the answer, since a watch holds a year, not a career. Onboarding's
experience question runs up to "Many years" (advanced). The coaching eval
suite holds it as a hard check (`cards_respect_capability`).

## 6. Data locality: device-max, server-minimum

Raw data is generated on the user's devices and provider accounts. The default is that it
**stays there**; the server is a brain, not a surveillance target. Concretely: phone-native
health data is read on-device by the Capacitor-wrapped app (HealthKit / Health Connect —
planned, §16 step 8) and never leaves the phone raw; provider data (e.g. Garmin FIT files)
stays in the provider's cloud — the server pulls and stores only the normalized subset below.

| Data | Lives |
|---|---|
| Raw on-device health data (HealthKit / Health Connect samples) | **device only** — never synced raw |
| Raw provider payloads (FIT files, anything without a consuming extractor) | **provider account only**; never re-stored raw server-side |
| Normalized observations the profile consumes (activity summaries + performed sets, health series points, body metrics, readiness self-reports, session logs) | device store, **and** a minimal server-side **observation store** |
| Pending manual logs (offline write queue) | device store until synced; manual wins on reconcile |
| Derived traits, plan + versions, chat transcript | server |
| Secrets (LLM keys, Garmin OAuth) | server only, never on device |

- The **observation store** (`app/data/observation.py`) holds normalized, append-only facts
  keyed for idempotency (`(provider, external_id)` within a source; time/kind/duration
  heuristic across sources). It is a subset of what exists upstream, defined by one rule:
  **no observation is stored server-side without a named feature/consumer**.
- Observations are immutable; derived traits are versioned. "Why did the coach believe X
  on date Y?" must always be answerable from traces.
- Multi-source identity resolution: manual entries win; dedupe within a source on stable
  ids. Unmatched provider activities are **stored, never dropped** — they feed the profile
  even when they don't match a planned session.
- Ingestion uses **sync cursors** per `(source, stream)` — incremental frontier plus a
  bounded backfill (on connect and on demand) so onboarding can bootstrap from history.

## 7. Onboarding: natural conversation with deep data analysis

The onboarding flow is conversation-driven, not slot-filling (`app/coach/onboarding.py`,
`intake.py`, `orchestrator.py`). Every user message is analyzed for profile insights, and
the coach asks only what it genuinely cannot infer.

**Core principle:** The coach builds a profile through natural dialogue, with deep analysis
of connected data sources. Ask only the irreducible; infer everything else from evidence.

**Phase A — deep bootstrap (a source is connected).**
1. Backfill the recent-history window (≈ 12 months, bounded chunks).
2. Perform **deep analysis** of workout contents, not just counts:
   - Usual lifts and weekly sets per movement pattern (what is trained, what is missing)
   - Equipment usage patterns (primary equipment, access levels)
   - Volume metrics (sets/session, weekly sets per movement pattern)
   - Intensity analysis (e1RM estimates from working sets, RPE/RIR trends)
   - Training patterns (weekly schedule, consistency, progression)
3. Synthesize a provisional profile with cited, confidence-stamped insights.
4. Present a natural summary: *"Over the last 9 months you averaged 2.8 sessions/week,
   mostly barbell work with squats, bench, and deadlifts as your top exercises. Your
   sessions are typically 45–60 minutes. I estimate your squat 1RM at ~140kg based on
   your 5x5 at 115kg. I'd call you intermediate — sound right?"*

**Phase B — natural conversation + confirm/correct.**
- The coach engages in **natural dialogue**, not a questionnaire. It asks follow-up questions
  that flow from the conversation, not from a predefined list.
- Ask only the irreducible: goal/intent, safety constraints, preferences, age, sex,
  lifetime history. Everything empirical is **proposed for confirmation**, not asked
  blind.
- Each confirmation creates a high-confidence declared overlay; each correction records
  a rejected trait + label and re-derives the affected plans.
- **Conflicts surface, never resolve silently.** "You said beginner; your logs say 15
  years" ends in a question, not an override.
- Every user message is analyzed for potential profile updates. The profile evolves
  continuously, not just during onboarding.
- Everything stays editable forever from the profile screen; onboarding says so.

**First open:** one welcome screen before the tabs, titled "Training that fits **you**" —
*Connect Garmin* (the Integrations providers; sign-in in place) or *Skip for now*,
"Optional. You can connect any time later in Settings." When the account has nothing
it can connect, the welcome is a plain intro with one *Get started*. The choice is
remembered server-side. Connecting starts the
import in the background and goes straight on to the questions; nobody waits for it. Today
shows "Finish setting up: N of 9 answered" with Continue while no plan exists, and You →
Settings → *Start over* clears the plan and the answers and reruns the questions, keeping
logged history and connections.

**Cold start (no source, no history):** intake — goal, experience, age, sex, days a week,
which days, workout length, equipment, injuries — asked **one question per message**, each with tap
answers that belong to that question only (`app/coach/onboarding.py` holds the order, the
wording and the chips). A tap is a structured answer applied in code with a short fixed
acknowledgement and the next question: no model call. Typed text goes to the model, which
may fill several answers at once (then the app asks the next missing one) or answer a
question mid-way (then the current question repeats). Connected data never answers a
step silently: once an import with strength history has finished, the steps it measures
(experience, days a week, which days, workout length, equipment) collapse into one confirm
message after the goal ("From your Garmin history: about 3 workouts a week, usually Mon,
Wed and Fri, … Right?" — *Looks right* records them as declared, *Change something* re-asks
only the picked items), replacing the Phase A summary during onboarding. History that lands
after a question was answered only adds what the questions didn't cover; a real conflict
(said 5 days, the data shows 2) is one question. Injuries count as answered only by an
explicit answer, never by keywords. When everything is in, a recap card lists the answers (each reopens its
question) with one "Build my plan" button; the Planner builds the plan with no rephrasing
call, and the app opens Today with "Your first workout: today / Wednesday" on top (the
plan-ready message keeps *See my first workout*). The first plan starts this week: the
chosen days still ahead become a short lead-in week before the block's first Monday
(schedule.start_this_week.v1). Age shapes the plan modestly and on the trace: from 60 an
extra rep in reserve for two weeks, joint-friendly picks and a balance finisher every
workout (age.older_adults.v1); 45 to 59 one gentler week (age.midlife.v1). Sex changes no
exercise or dose: no claim in the rule book backs a sex-specific program
(sex.same_program.v1). The first workout says what to lift on every exercise: the starting
weight when one is known, else a plain cue from the reps in reserve ("Pick a weight you could
lift 2 to 3 more times than the reps shown"), "Bodyweight", or a hold. Effort reads as reps
in the tank, never "RIR". *I know my weights* takes the usual weight × reps on the plan's
main lifts as declared `known_weight:<lift>` traits; they set starting weights (winning over
older history, giving way to sets logged after them) without changing the plan's structure.
After a logged workout its sets set the next workouts' weights, said once on the next
workout ("Weights set from your last workout"); deleting the log takes them back
(load.e1rm_start.v1, `app/coach/start_loads.py`). It converges to the same profile structure, but the coach will need to ask more
questions initially until it can infer from behavior. With no LLM key, tapping through
onboarding still works down to the plan; typed chat is unavailable — no key, no chat
answer ("The coach is offline right now. Tap an answer instead.").

## 7.5 Conversation analysis: continuous profile refinement

Every user message is a potential source of profile information
(`app/coach/conversation_analyzer.py`, `profile_refiner.py`). The coach analyzes
conversation naturally, without forcing responses into predefined slots.

**Intent classification:** Each message is classified by intent (DECLARE_GOAL, REPORT_WORKOUT,
ASK_ADVICE, DECLARE_EXPERIENCE, etc.) to understand what the user is communicating.

**Entity extraction:** The coach extracts structured entities from natural language:
- Exercises (squat, bench press, deadlift, etc.)
- Equipment (barbell, dumbbells, machines, etc.)
- Numbers with context (weights in kg/lbs, reps, sets, durations)
- Body parts, goals, experience levels, preferences

**Trait inference:** Extracted entities are mapped to potential profile traits with
confidence scores. For example:
- "I just did 5x5 squats at 100kg" → potential traits: reported_performance:squats,
  e1rm:squat (estimated)
- "I have a full gym at home" → potential trait: equipment_access = [barbell, dumbbells, etc.]
- "I've been lifting for years" → potential trait: experience_level = intermediate/advanced

**Continuous refinement:** The profile evolves with every message through:
1. Trait extraction from conversation
2. Validation against existing profile
3. Corroboration across multiple observations
4. Conflict resolution (declared > inferred)
5. Confidence scoring and decay over time

**Natural follow-ups:** The coach generates context-aware follow-up questions that flow from
the conversation, not from a script. If a user mentions an exercise, the coach might ask about
their experience with it. If the profile is missing critical information, the coach asks
naturally within the conversation context.

**Confirmation management:** Low-confidence inferences are held for confirmation. The coach
asks "You mentioned X, is that right?" at appropriate moments, not as a separate validation
step. Only **user-steerable** traits are ever queued as a Yes/No question — things the
athlete controls and can meaningfully answer: goals, session length, frequency / training
days, available or preferred equipment, avoided exercises, self-rated experience
(`CONFIRMABLE_TRAIT_KEYS`). Hard facts read from a connected source ("ran a half marathon in
October"), data inferences ("body battery dips after short sleep") and **training history**
(what the athlete already does: activity mix, usual exercises, races) are kept silently —
accepted when confident, otherwise left as low-confidence traits — and stay correctable or
deletable from the profile screen. Every trait has one category (`trait_category`: about,
preferences, history, strength, training, recovery, other); history is planning input, not
a question — an endurance goal builds on the sport the athlete already practices (running
rather than cycling for a runner). History lists hold general categories ("running",
"core"), never raw workout titles ("Abs 9 Min"). The app plans workouts, so session
length is one number, the gym-workout length; there is no per-sport duration preference
("preferred running duration" — a run's length depends on its purpose). Running instead
feeds endurance history (runs/week, weekly running minutes, longest recent run). Conflicts between inferred and declared data always surface as questions, never
resolved silently.

## 8. The coach

- **Orchestration** (`app/coach/orchestrator.py`) — one chat spine behind the UI
  (`POST /chat`, `GET /chat/status`). The LLM drives conversation via tools (`get_plan`,
  `find_exercises`, `propose_plan_change`, `explain`, `log_session`, `log_extra_workout`,
  `correct_logged_workout`, `record_exercise_preference`, `sync_to_garmin`,
  `search_knowledge`, `plan_event`, `cancel_event` — `app/coach/tools.py`);
  onboarding and plan edits are both structured-output proposals validated deterministically.
- **Free-form session edits** (`app/coach/session_edit.py`) — the coach decides what a
  session contains; code keeps it safe instead of narrowing what can be said. `get_plan`
  shows each exercise's dose (sets×reps @RIR), session minutes, hard sets per muscle per
  week and the validator's limits (next two weeks in full, later weeks in short or by
  `week`); `find_exercises` lists catalog names that suit the athlete. In
  `propose_plan_change`, `set_exercises` gives a session's complete ordered list (keep by
  prescription id, add by catalog name, new sets/reps/RIR; anything left out is removed),
  with `add_exercise`, `adjust` and `remove` as shorthands, `apply_to: rest_of_block`
  carrying the change to the later sessions of the same template (their own progression
  kept, deload weeks lighter), and `add_session` taking the coach's own exercises. Every
  picked exercise is screened (catalog, equipment, sore areas/injuries, capability rungs,
  dislikes), missing numbers come from the planner's defaults, rests are re-derived, and
  the whole plan goes through the validator. What doesn't pass comes back to the coach as
  `dropped` / `new_issues` (a model's named swap is never silently replaced), and the model
  reads a proposal back as plain change lines so the verdict is never cut off.
- **Log corrections** (`app/coach/log_correction.py`) — the coach corrects a session
  already trained, including one matched from a Garmin pull: another exercise done in a slot
  ("the row machine instead of the chest-supported row"), other numbers (only what the
  athlete said; the rest stays as recorded), a skipped or an added exercise. The slot then
  names what was done and keeps the planned exercise (`planned_exercise_id`), so the watch's
  sets still pair with it on any later pull; Garmin records the athlete's numbers replace go
  to `replaced_actuals`. The profile evidence is rewritten: manual set records carry
  `supersedes` (the day and the session's slots), and a provider set that day pairing with
  that slot isn't counted again, whichever arrives first (manual wins, §2.6). Deleting the
  log undoes all of it. "I like X better than Y" is a declared preference
  (`record_exercise_preference`, or `prefers_it` on a correction): `liked_exercises` lead
  the planner's and `find_exercises`' picks (ahead of an equipment preference),
  `avoided_exercises` stay out of automatic picks.
- **Ad hoc sessions** (`app/coach/ad_hoc.py`) — the athlete decides when they train.
  `propose_plan_change` can `add_session` (a one-off workout on a date, built by the
  planner around the muscles trained the day before/after) and `move` a session;
  `log_extra_workout` records a workout done outside the app (free-text exercise names
  resolved to the catalog) as a `done` ad hoc session. A session goes in the plan week of
  its calendar week; a day before the block starts goes in a lead-in week (index 0, then
  -1…), which volume and the validator count but progression checks skip. Days after the
  block ends are refused (that's a new block). The model names days as the athlete said
  them ("thursday", "yesterday") and the server resolves dates in code (a weekday beats a
  miscounted ISO date); the chat context carries today's weekday, a two-week calendar,
  when the block starts and the next sessions. When a turn proposes adding/moving days,
  the reply is written from the proposal (dates, exercises, "tap Apply"), not by the
  model. Extra sessions build around recent training: patterns trained in the last two
  days go last, no exercise from the last four days (or the next two) repeats, the
  athlete's own plan lifts come first, and a full-body extra has at most two lower-body
  patterns. Expert-level catalog skills (one-arm chin-up…) are only picked for advanced
  lifters, here and in the planner, and a swap's own pick is never harder than the lift it
  replaces.
- **Pending proposal** (`app/coach/pending_proposal.py`) — the last applicable proposal the
  coach showed is kept on the user until it is applied (or a new plan replaces the plan,
  or 24 h pass). Other writes to the plan (a Garmin pull, a logged workout) don't drop it.
  Its extra sessions aren't in the plan until Apply, so they are laid over the plan for
  `get_plan`, the working set and the disposer: "that exercise is too hard", "make Thursday
  upper body", "skip Saturday" revise the proposal and the athlete gets a new card. A tool
  loop that runs out of rounds says what went wrong; it never promises to get back later.
- **No change without a card** (`app/coach/reply_guard.py`) — a proposal exists only as a
  card. A reply that says the plan or the proposal changed ("I've updated the proposal…",
  "tap Apply") while no propose_plan_change succeeded that turn gets one more round to
  propose it; if the model still answers in prose, the reply is replaced by an honest
  "nothing changed" (with what went wrong).
- **Stated preferences** — "I prefer dumbbells or machines over barbells" is saved as a
  declared `preferred_equipment` trait (only what is preferred, not what it is preferred
  over), read deterministically from the message as well as by the analyzer. The planner
  and `find_exercises` pick that equipment first within a pattern; it ranks, it never
  filters (equipment access does that).
  No key or unusable model output ⇒ no chat answer (503 / 502) — there is no deterministic
  fallback for chat.
- **Context discipline** — bounded working set (`CONTEXT_TOKEN_BUDGET` = 12k tokens by
  default): prompt-cached stable prefix (system prompt), profile narrative + active
  traits, this week + today of the plan (never the whole plan), retrieved knowledge when
  relevant, rolling summary, last `RECENT_TURNS_VERBATIM` (6) verbatim turns. Full transcript
  persists in the episodic store for retrieval; compaction on `COMPACTION_TURN_THRESHOLD` (16)
  turns folds older turns into an incremental, bounded LLM summary (prior summary + newly
  folded turns, batched every `COMPACTION_BATCH_MESSAGES`; keyless → bullet digest; a
  failed call keeps the previous summary); tool-result clearing on bulky turns.
  **Retention:** messages older than `CHAT_RETENTION_DAYS` (90) are deleted from the
  transcript once the rolling summary covers them (never the summary's cutoff message,
  never the newest `CHAT_MIN_KEPT_MESSAGES` (100)); durable facts already live in the
  profile. `GET /chat/messages?limit=&before=` pages the transcript newest-first so the
  chat opens at the latest message and loads older ones on scroll.
- **Athlete state** (`app/coach/athlete_state.py`) — what is true *today*, rebuilt from the
  stores on every read and sent each turn as a working message (not the cached prefix):
  recovery (HRV vs its baseline, last night's sleep and score, body battery, Garmin
  training readiness, resting HR vs baseline, today's check-in, sore regions) read to
  `stretched` / `ok` / `unknown` with reasons; the last 14 days of training from every
  source (plan sessions as *prescribed → did* with reps, load and RPE, or skipped / missed;
  Garmin runs, sports and strength workouts that matched no session, with the muscles they
  loaded); and where the block is. The coach progresses or holds from prescribed vs done,
  and never refuses: an extra session it asks the server to build leaves out muscles
  trained off-plan the day before/after and keeps +1 RIR on a stretched day, and a
  proposal that loads the next two days while recovery is stretched, or on muscles trained
  off-plan next to it, comes back with an `advisories` line the coach reports with an
  easier option. "Sore" / "stiff" / "achy" is dated soreness protected for
  `SORENESS_DAYS` (4), never an injury; pain and injury words are durable injuries, cleared
  when the athlete says they're better (`clear_limitation`, or rejecting / correcting the
  injury trait on the profile page).
- **Knowledge (RAG)** — curated, cited Knowledge Packs (`app/knowledge/packs/`: training,
  periodization, recovery), generated from the rule book's claims and checked sources
  (`app/rulebook/pack.py`; a test fails when they drift), behind a curation gate (staged → scored →
  promoted, manual review, versioned) in `app/knowledge/`; never free-form fine-tuned
  opinion. Methodology and voice are emulated, sources cited; proprietary programs and
  named coaches are never reproduced. In the chat spine (`app/knowledge/chat_context.py`):
  each turn deterministically retrieves the approved-pack entries relevant to the message
  (none for plan edits / confirmations) into the working messages — never the cached
  prefix — with a `[source:<pack>:<entry>]` tag each; the tool loop can `search_knowledge`
  for more. Tags in the reply become numbered `[n]` markers plus `citations` on the chat
  response (entry + underlying source), rendered as a sources list under the bubble; a tag
  naming no approved entry is dropped, so no fabricated citation reaches the user.
- **LLM gateway** (`app/llm/gateway.py`) — model-agnostic (`anthropic` | `google` |
  `mistral`), task-routed by tier (`app/llm/routing.py`: cheap for chat/crystallization,
  mid for intake/plan-generation/adaptation, premium on explicit request; intake
  comprehension needs the mid tier), structured-output first, per-request timeout
  (`LLM_TIMEOUT_SECONDS`), per-request cost metering surfaced at `GET /usage` and in the
  app's usage view (You › Settings). Estimated steady-state spend for a single power user: single-digit
  dollars per month with prompt caching on the stable prefix. Each user has a hard monthly
  budget (`LLM_MONTHLY_BUDGET_USD`); at the cap, `POST /chat` returns 429 budget-reached and
  `GET /chat/status` reports it, so the UI pauses chat while non-chat features keep working.
  BYOK (a user-supplied provider key) lands with per-user encrypted secrets in the SaaS
  step (§14); today only operator keys exist.
- **Provider ops live outside the loop (Mistral Studio).** The coach is *not* a Studio
  Managed Agent: the harness, task routing, metering, offline mode, and prompt caching stay
  in `LLMGateway`, because a hosted agent runtime would store sessions holding profile
  context (against the §6 locality posture) and would break the no-key mode.
  Studio (La Plateforme) is the ops console around the gateway instead: API keys, billing and
  spend alerts (mirroring `GET /usage`), rate limits, EU residency via `api.eu.mistral.ai`.
  Two of its features are adopted at the edges: offline evaluations to justify the
  task→model routing table, and the agent playground as the workbench for system prompts —
  vendored into the repo as versioned files so self-host runs identically.
- **No key ⇒ no chat, everything else intact.** Without a key, `POST /chat` returns 503
  `no_llm_key` and the UI pauses the composer behind an explicit "chat unavailable" state;
  plan, calendar, logging, profile, and sync all keep working (device cache + queued logs).
  `LLMGateway` has no stub: keyless it raises `LLMNotConfiguredError`, and tests never
  impersonate a model — they are unit tests for deterministic components plus real
  integration tests against the live LLM/Garmin APIs (`services/api/tests/integration/`,
  markers `llm` / `garmin`).

## 9. Adaptation — the loops, as profile consumers

| Loop | Cadence | Input | Mechanism | Guardrail |
|---|---|---|---|---|
| **Short** (in the moment) | per message / `POST /plans/{id}/adapt/preview` with a message | pain/injury statement, readiness + self-reported mental state today, per-exercise history | scoped diff on the sessions the athlete means (reshape / swap / ease / skip), every exercise screened; LLM proposes, deterministic pain-swap fallback offline | session-swap validator + pain screen; never blows up the week |
| **Medium** (weeks) | post-pull + manual trigger (`POST /plans/{id}/adapt/preview` without a message) | adherence, RPE trends, e1RM progression, ACWR, recovery, stress/motivation trends, trait confidence | block-level volume/intensity/frequency diffs (±1 set, small intensity moves) | corroboration (≥N sessions/weeks), capped change per pass, never whipsaws — the same confidence ladder that gates traits gates diffs |
| **Long** (months) | monthly/quarterly | long-term capacity trends, detraining, knowledge base updates | profile re-estimation (keeps the model honest); knowledge curation via the gate; feeds a future macrocycle/season planner as `PlanningInputs` | manual curation review; versioned, reversible |

All three live in `app/coach/adaptation.py` (+ `medium_loop.py`, `long_loop.py`,
`short_loop.py`) and share one mechanism: propose a typed `PlanDiff` → `validate_and_apply`
on a copy → compare-and-set persist (`POST /plans/{id}/adapt/apply`; 422 on a new hard
violation, 409 on a stale version). The scheduled freshness path is the in-process
scheduler: daily ~6am Garmin pull → fold Actuals → crystallize → post-pull review +
analysis-done messages to the main conversation (`app/scheduler.py`,
`app/coach/feed.py`); a dedicated worker container is a later option (§14).

**Knowledge synthesis** (long-loop knowledge updates, `app/knowledge/periodic.py`): checked
daily after the pull, it runs at most once per `cadence_days` (7) over only the
observations since the last run (capped at `max_observations`), skips keyless or at the
budget cap, and makes one metered `synthesis` call. Its insights wait in the curation gate
— no auto-approval — persisted at `KNOWLEDGE_STATE_PATH`. Approving an item applies it to
a `synthesized-*` pack (`pending_review`); only promoting that pack
(`POST /knowledge/packs/{id}/promote`) makes it citable in chat. `GET /knowledge/curation`
lists the queue, `POST /knowledge/curation/review` decides an item,
`POST /knowledge/synthesis/run` triggers a run manually. Wiping user data drops it all.

**Calibration bridge** (profile → planner):

```python
PlanningInputs:               # app/models/profile.py
  days_per_week            # measured, confirmed
  session_minutes          # measured
  experience_band          # weighted vote of indicators; low agreement ⇒ ask
  volume_targets           # per muscle, from measured tolerance
  starting_loads           # movement-pattern e1RM × % target
  avoid / exercise_prior   # injuries + avoided + revealed preferences
  preferred_equipment      # ranks first within a pattern (never minus the never-list)
  never_equipment / never_exercises  # declared hard exclusions (structured profile, §5)
  training_days            # weekdays to schedule on when recovery allows
  weekly_sets_by_pattern / undertrained_patterns  # the baseline a plan progresses from
  capabilities             # family → rung, measured | declared, ready (capability model, §5)
  coaching_push            # low | moderate | high: stretches per block
  novelty_appetite         # low | moderate | high: new exercises a block brings in by choice
  ramp                     # detraining band → conservative ramp
  confidence               # profile-level; low ⇒ conservative + more questions
  recurring_events         # declared weekly events (weekday, activity, muscles, unavailable)
```

Beside `PlanningInputs`, `plan_service.create_plan` hands the planner the athlete's
history (`novelty.History`: earlier blocks, logged lifts, vetoes) for the novelty budget
(§10), and puts the planned events on the new block (one-offs still ahead, weekly ones on
every week).

**Forecasts** (`app/coach/forecast.py`, rules `forecast.*`). When a block is built
(`plan_service.create_plan`), 3-5 of its key lifts get a forecast on `Block.forecasts`: main
lifts first, then loaded compounds, only lifts with logged weights (no bodyweight or timed
work). Each is an e1RM band per week plus the same band as the weight for the bottom of the
rep range at the prescribed RIR ("Barbell back squat 115 kg × 4, likely 110-120"); week 1
is the load the plan starts the lift on (same e1RM, same Epley inversion as
`planner._starting_load`). The weekly rate is the athlete's own straight line through their
weekly best e1RM over the last year, blended with a prior by training age (beginner /
returning 1 %, intermediate 0.5 %, advanced 0.25 % a week) until 12 weekly points; a falling
line holds at 0. It is scaled by usual attendance (measured days/week against the plan's)
and by a quarter of the block's change in weekly sets on the lift's pattern (±15 %); deload
weeks hold. The band is ± the scatter around the trend (at least 2.5 %), ×1.5 on a prior
rate or a last log over 4 weeks old, +10 % per week out; after a break of over 4 weeks the
start drops 1 % per week off beyond two (at most 15 %). Deterministic, no LLM numbers
(§2.2); stdlib `statistics.linear_regression` (numpy/scipy no-go: one line fit doesn't
need them). A block built before forecasts gets one on read, persisted by the daily job.

Expected vs actual (`forecast.check`) reads the plan's Actuals: a set's RIR comes from its
RPE, else the prescription's target, so a set done as prescribed reads on the plan's e1RM.
Ahead of the band acts once 2 sessions beat it (+1 set on the lift's next session in the
medium loop, unless recovery is low); inside carries on; below 2 weeks running first looks
for a visible cause over those weeks (a quarter or more sessions missed, sleep under 6.5 h
or 0.5 h below the 4 weeks before, HRV ≥ 1 SD under its 28-day level, 90+ min a week of
sport outside the plan loading the lift's muscles) and names it, then eases a set on the
next session; when the only cause is missed sessions it says so and keeps the dose.
When the block is over, `forecast.review` says per lift what was predicted, what was lifted
and what changes next block; the daily job posts it to the coach chat once
(`Block.forecast_reviewed`). `GET /plans/{id}/forecast` serves forecasts, status and review;
the coach reads them with `get_forecast`; Plan shows a "Lift forecast" card (this week's
target per lift, Ahead / On track / Behind, the week strip and the rate behind it on tap).

**Planned events** (`app/coach/events.py`, `rescheduler.py`, `event_service.py`). A future
commitment ("bouldering Wednesday", a football match, travel, illness) is a `PlannedEvent`
on the plan (`Plan.events`): date (and `end_date` for a stretch of days), activity, minutes,
intensity (easy / moderate / hard), the muscles it loads (the same sport map `athlete_state`
reads Garmin activities with; or the ones the athlete names: "legs", "grip"), or
`unavailable` (no training then). The coach records one with `plan_event` (the day as the
athlete said it, resolved in code), the app with `POST /plans/{id}/events`; it is saved
straight away (a fact, like a logged workout), and what it does to the sessions is a
proposal: the deterministic rescheduler tries every placement of each affected week's open
sessions on the free days of their own week (≤6 sessions and 7 days, so it is exact and
instant, no solver), plus skipping one and easing the lifts that load the event's muscles
(one set fewer, one more rep in reserve). Each candidate is scored (`events.option_score.v1`:
100 × share of the week's sets kept, minus 3 per set for the event's muscles within 48 h of
it, weighted by intensity (`events.spacing.v1`), 5 per lifting session on a hard event's
day, 3 per session moved and 1 per day it moves), checked by the safety validator on a copy,
and the card shows the best plus the best of each other kind of change (2-3 options,
recommended first, each a plain `PlanDiff` the usual apply path commits; the card's `ops`
are the recommended one's). A week that already works around the event gets no options.
Moves in one diff land together, so two sessions can trade days. A session never stays on a
day the athlete can't train, done and past sessions never move, and a session never
changes week. The coach's reply for that turn is written from the tool result (what was
noted, how many options, which one it recommends), so dates always match the card.
A weekly event (`every_week`) goes on every remaining week of the block as one `series`,
the options make the same change every week, and the pattern becomes the declared
`recurring_events` trait: Schedule › weekly events in the profile, and
`PlanningInputs.recurring_events`, from which the planner picks the weekdays for the next
block (never a day they can't train, the sport's muscles 48 h from lifting for them, the
week wrapping Sunday to Monday, closest to their usual days; `events.recurring.v1` on the
block's trace). One-off events still ahead carry over to a new block. Upcoming events (14
days) are on the coach's per-turn state note, and a proposal that puts work for an
event's muscles next to it gets an advisory. `cancel_event` / `DELETE
/plans/{id}/events/{eid}?series=true` removes one (a series also leaves the trait);
sessions already moved stay where they are. Garmin still shows the climb after it happens
as an off-plan activity, counted as training load as before.

The planner accepts `PlanningInputs` when present and falls back to generic defaults when
absent. The safety validator stays the single verdict in both cases.

## 10. The deterministic engine

- **Planner** (`app/coach/planner.py`) — periodization (full body up to 3 days/week, upper/lower
  from 4 so no muscle is trained on back-to-back days), exercise selection from the catalog
  (primary muscles, equipment filter, declared-injury exclusions, mechanic/level/force),
  sets/reps/intensity, progression rules, deloads, date arithmetic and timezones. The goal
  sets the dose (`GOAL_PARAMS` by `rest.goal_band`): strength 4-6 reps @RIR2 with 4 sets on
  each session's main lift, hypertrophy 6-12 @RIR1, conditioning / fitness / fat loss
  10-15 @RIR2, each with its own isolation range. The session window
  (`session_minutes`, declared or measured) sets how much fits: up to 7 exercises for a long
  window, trimmed from the tail until work + rests fit (never below 3), decided once per
  slot so every week runs the same sessions. `undertrained_patterns` lead every session that
  can take them, and the lifts the athlete already does (`preferred_exercises` →
  `exercise_prior`, plus declared preferences) are picked first within a pattern.
  **Rest** (`app/coach/rest.py`) is prescribed per exercise: between sets by lift type (main
  lift / heavy barbell squat-hinge > other compounds > isolation > core holds), intensity
  (≤5 reps counts as heavy; ≥3 RIR recovers faster) and goal (strength 3:00 / hypertrophy
  2:30 / conditioning 2:00 on heavy lifts); supersets and circuits (any run of adjacent
  exercises sharing a tag, `sets` = rounds) rest once per round, none between exercises
  unless the coach stated a pause. Timed work (`work_seconds`: a 60 s plank, 1 min of leg
  raises) ends on time; a rest the coach states (`rest_override_seconds`, e.g. "30 s pause")
  wins over the defaults and survives re-derivation; between exercises the longer of the two rests, floored at 1:30 for setup, capped at
  3:00. A swap re-derives the session's rests. Each session carries `estimated_minutes`
  (working sets + every rest).
  The athlete's never-lists are hard exclusions in selection (`_Constraints.never_reason`),
  shared with the coach's exercise screen (`session_edit.Screen`) and every substitute.
  Side-effect-free: the only pure-math, portable part of the system (a later on-device port
  is an option, not a commitment).
- **Rule book + decision trace** (`app/rulebook/`, v1.0.0). The planner's doses, rests,
  frequencies, split, pattern order, deloads and ramps come from a versioned rule book
  instead of scattered constants (`GOAL_PARAMS`, `REST_TABLE`, the weekday spread… are
  read from it). Three files: `sources.json` (reviews, meta-analyses, position stands,
  guidelines and consensus statements only, each opened and checked, `checked.read` =
  full_text | abstract; a source checked only for its citation can't back a claim),
  `claims.json` (structured mechanism claims: variable → effect → for whom → evidence
  level → certainty, citing sources) and `rules.json` (id with version, `when`, `then`
  inside the evidence `range`, plain `why` text, `basis` evidence | consensus | convention
  | preference | safety, the claims behind it). Rules give ranges, not false precision;
  inside a range the planner picks what fits the athlete. `basis: convention` marks
  coaching practice with no study behind it. Safety rules are `locked`: they document the
  validator's invariants (code, tested equal), which the evidence engine never changes.
  `status: reference` rules (concurrent training, busy weeks, older adults, protein,
  sleep, HRV) are seeded for the coach and later work, not read by the planner yet.
  Every `Block`, `Session` and `Prescription` carries a `why`: the rule ids that fired,
  the athlete facts they used (`facts`) and plain coaching text ("6-12 reps, 1 rep short of
  failure: muscle grows across a wide rep range as long as sets end close to failure").
  A prescription's trace covers why it was picked (pattern order, main lift first,
  undertrained lead with the measured weekly sets, a lift they already do, preferred gear,
  the block's stretch), its dose, the main-lift volume, deload / ramp, starting load and
  rest (re-derived with every rest). An edit (swap, dose change, rewritten session) drops
  the planner's stale reasons and records the change (`change.coach.v1`, `app/coach/trace.py`).
  The trace stays out of the model's context. The evidence sits behind
  `GET /rulebook/rules/{id}` (rule + claims + sources, for a "Why?" menu) and
  `GET /rulebook`; the coach never quotes research unprompted. **"Why?" on demand**
  (`app/coach/explain.py`): Plan → "Why this plan?" shows the block's reasons, Workout
  details → "Why this workout?" (session reasons + why each exercise was picked) and a
  "Why?" per exercise (pick, dose, volume, load, rest). Each reason reads in plain words;
  "Evidence" one tap down opens the rule's basis (research / consensus / coaching practice
  / preference / safety), its claims with certainty and the checked sources. The coach's
  `explain` tool reads the same trace ("why squats on Monday?"), resolving what the model
  names leniently (an id, an invented id read for its words, the exercise as the athlete
  said it, a day), and returns the reasons with a rule to answer from them only; claims and
  sources only with `evidence=true` (the athlete asked for research). The rules an answer
  used come back on the chat response (`reasons`) as "Why?" chips under the reply that open
  the same evidence. **Evidence engine** (`app/evidence`, roadmap PR 10). Part 1, the
  audit: PaperQA2 checks every claim against the sources it cites. A local source library
  (by the maintainers, outside the checkout) holds each source's text: the
  operator's own copy in `manual/` first (a paywalled PDF), else Europe PMC open-access
  full text, else an open PDF found by Unpaywall, else the abstract. Per claim PaperQA2
  indexes only that claim's sources and writes a cited answer to "do they support it, as
  stated?"; a second call turns it into a verdict (supported / partly / not supported /
  contradicted / not found, the certainty the evidence warrants, population match, what
  each source says, a suggested rewording), and plain code flags what to review (verdict,
  certainty, population, a contradicting source) and where the check was weaker (only an
  abstract where the rule book read the full text, no open text). It runs by hand only
  (`evidence-audit.yml`, capped by `max_cost`). Part 2, the refresh
  (`app/evidence/discover.py`, `refresh.py`, monthly `evidence-refresh.yml`): each claim
  carries Europe PMC search terms; a scan finds open-access reviews, meta-analyses,
  guidelines and consensus statements published since the last one (a single trial never
  becomes a candidate), a cheap model screens the abstracts, PaperQA2 reads each affected
  claim's old and new sources together and a proposer says keep or update (statement,
  certainty, population, sources, the numbers of rules built on the claim). Guardrails in
  code: a change needs a new review behind it, certainty moves one level, only parameters
  with an evidence range move and by a capped step (rest 30 s, sets 1, weekly sets 2, reps
  2, RIR 1, days 1) with a new review read in full, never a locked, convention or
  preference rule. A challenger on another provider looks for what's wrong; up to 3
  rounds, no agreement, no change. Accepted changes are written (the whole rule book
  validated first), the rule book version goes up a minor, `app/rulebook/changelog.json`
  records each one, and the change must pass the keyless tests and the coaching eval
  suite before it ships as a PR whose description is one everyday sentence per change: the
  operator only sanity-checks it ("does this sound ridiculous?") and merges; reverting it
  rolls it back. The audit fixes what it flags the same way (`app/evidence/fix.py`: the
  claim is corrected to its own sources, no new source, same limits and challenger, same
  gates and PR).
- **Plan length** (`app/coach/plan_length.py`, rules `block.length.*`). Coaches put a
  lighter week every 4-8 weeks, and how often depends on how the athlete responds (claim
  `deload_reduces_volume`), so the length is chosen per plan, the last week lighter: the
  athlete's own number wins (2-16 weeks); else a **big day** they want to be at their
  best for (`PlannedEvent.peak`: a race, a competition) 3-8 weeks out ends the plan, its
  week lighter and nothing on the day or the day before (claim `taper_before_event`);
  else **how the last plan went**: at least 75 % of the workouts done and no forecast lift
  below its band → a week longer, up to 6; a lift below its band or worn-out readiness
  check-ins → back to 4; otherwise the same length; with no plan before, 4. A ramp-up week
  after a break comes on top (`block.length.ramp.v1`). `Block.base_weeks` keeps the chosen
  length for the next plan.
- **Check-ins** (`app/coach/check_ins.py`). The coach asks on its own at checkpoints of the
  plan, one short question with taps, at most one a week (the end-of-plan one may come 2
  days after another), nothing new while one is open (3 days) or the plan is on hold:
  **first_week** (first week done: too easy / about right / too hard / too long),
  **missed** (the last two planned workouts didn't happen: do the days still work?),
  **recovery** (device recovery numbers low 3 of the last 4 days, or worn-out readiness
  ratings), **behind** (a lift under its forecast band 2 weeks with no cause in sight) and
  **end_of_plan** (the lighter last week starts: how it went, likes, dislikes, what to
  change; the coach then asks what's coming up). The daily job posts it (9 am) with its
  taps stored on the message (`ChatMessage.quick_replies`); a tap is read in code, typed
  words by the message reading, which is given the question (`check_in` answer fields,
  `check_ins.ANSWER_VALUES`). The answer is kept on `Block.check_ins` and shown to the
  coach in its context, which acts on it. An answer that calls for a change gets it on a
  card the same turn, worked out in code (`check_ins.adapt`: too hard → a set fewer per
  exercise for the rest of the plan, too easy → a rep fewer in the tank or a set more,
  too long → a set fewer on the smaller exercises, worn out / run down → a lighter 7 days),
  offered once (`CheckIn.offered`).
- **Next plan** (`app/coach/next_plan.py`, rules `feedback.*`). The day after a plan's last
  workout the daily job builds the next one when the athlete was still training (a
  workout in its last 3 weeks, or an end-of-plan answer) and posts it with what changed;
  otherwise it asks once ("Build my next plan" builds it). Every new plan reads the last
  one's check-in answers (the end-of-plan one last): too hard → a set fewer per exercise,
  too easy → a step harder, too long → their workout length down 10 min (kept as their
  setting), something new / the same → the novelty budget, worn out → the lighter week
  sooner; each lands on the plan's trace and in its ready message.
- **Novelty budget** (`app/coach/novelty.py`, rules `novelty.*`). A new block keeps what
  the athlete did last block, slot for slot (a lift held for a block is what lets progress
  show), and brings in a new exercise only for a reason. Chosen changes, capped by the
  coaching style novelty (low 0, moderate 2, high 3 per block): a **stalled** lift (no new
  best in its last 3 logged exposures; main lifts too, longest stall first), then an
  **accessory run long enough** (2 trained blocks at moderate, 1 at high; main lifts never
  rotate for that). A replacement trains the same movement pattern with the same mechanic
  and force, is a real variation (not the same lift under another catalog name), is new to
  last block, fits every day it lands on, passes the planner's constraints (within the
  athlete's rung, never-lists, injuries) and ranks their preferred gear, then the same gear,
  first. A slot nothing the athlete knows can fill (an undertrained pattern, new equipment,
  the block's stretch) gets a fresh pick outside the budget. Every new exercise carries a
  `novelty` trace entry and is listed on `Block.novelty` (`NewExercise`: need, reason,
  what it replaced, status) for the block-start card in the Plan tab, where the athlete
  keeps or vetoes it (`POST /plans/{id}/novelty/{exercise_id}`). A veto swaps it back in
  every session still to do (the lift it replaced, else one they know, else the next
  fresh pick, which then shows on the card) through the plan's diff path, and is
  remembered on `UserModel.novelty_vetoes`: that exercise is never offered as new again,
  and three vetoes in one family (capability ladder, else movement pattern) is a revealed
  dislike: no new exercises are offered there, the known ones stay. With no history (a
  first block for someone with nothing logged) the budget is off and there is no card.
  Goal carryover picks (bouldering: hangs, rotator-cuff work) wait for planned events
  (roadmap PR 7); the rules are `basis: convention` until the evidence engine checks the
  exercise-variation reviews in (PR 10).
- **Safety validator** (`app/coach/safety.py`) — hard invariants (per-muscle weekly volume
  ceiling, same-muscle back-to-back recovery, week-over-week progression jumps, per-session
  set caps, structured emptiness) and non-blocking advisories (under-volume vs target range,
  deload-exempt). Every file it loads comes from the catalog; it never trusts generated
  ids. Pain screening classifies pain vs injury and extracts regions to route swaps.

## 11. Garmin integration

Grounding fact (2026-10): Garmin's official Connect Developer Program is paused to new
applicants; existing partners keep access. Until it reopens:

- **Read (activities, recovery, sleep, HRV):** official **Personal API** with a scoped
  user key — no email/password (`GARMIN_PERSONAL_API_KEY`, `garmin-personal-api` extra;
  `app/integrations/garmin/personal_api_adapter.py`). Preferred for all pull operations.
  Endpoints: `POST /sync/garmin/pull`, `GET /recovery`; plus the scheduled daily pull (§9).
  A pulled strength activity's REST sets become the rest actually taken after each set
  (`Actual.rest_seconds`).
- **Push (create + schedule workouts):** unofficial `python-garminconnect`
  (session-scraping; MFA + OAuth token cache; 429s; expiry re-seeded by a CLI — `GARMIN_EMAIL`
  / `GARMIN_PASSWORD` / `GARMIN_TOKENSTORE`, `garmin` extra). Push writes the full strength
  workout (repeat-sets, rep/time end conditions, supersets and circuits as one repeat group
  of rounds, the prescribed rest between sets / exercises of a round / rounds / exercises
  as timed rest steps, estimated duration) **and
  schedules it on the Garmin calendar** for the session date, timezone-correct, so it
  reaches the watch. Push is a **rolling window**: only upcoming `planned` sessions, at most
  `GARMIN_MAX_APP_WORKOUTS` (default 7, about two weeks at 3–4 sessions a week) at a time since Garmin and the watch cap stored
  workouts; later sessions are queued and the daily scheduler tops the window up. To make
  room it deletes only workouts the app created (a registry of pushed workout ids, the
  `pushed_workouts` sync cursor; never a user-created workout): past sessions, a session's
  previous copy, a replaced plan. Unchanged sessions are not re-pushed; writes are paced and
  429/5xx are retried with backoff, and a persistent rate limit or a full library stops the
  push with the reason. The server never prompts for MFA (it fails with the re-seed
  command instead of blocking). `POST /sync/garmin` is `dry_run=true` by default (payload
  preview only).
  One-time token seeding from a terminal:
  `uv run --extra garmin python -m app.integrations.garmin.seed_tokens`.
- **One Sync, both ways.** The athlete never chooses between pulling and pushing: the app
  has a single **Sync** (`POST /sync/jobs`, `kind=sync`, `app/coach/sync_runner.py`) that
  pulls every connected source, then brings the watch up to date with the plan. It is
  idempotent and re-syncs as little as possible: each provider is read from a few days
  before its last sync (`OVERLAP_DAYS`, for late uploads and last night's sleep), or the
  first window the first time; already-stored data is never stored twice; the plan fold,
  profile rebuild and coach review run only on new data; and the push re-sends only the
  workouts that changed (payload fingerprint + one calendar read), so a second tap with
  nothing new sends nothing and says "Everything's up to date". A failed send is a warning
  on a sync whose pull went through. `kind=push` (send only) stays for the API.
- **Posture by deployment.** Self-hosted v1: both directions on — read via the Personal
  API, push via the unofficial lib, with your own credentials on your own server. In the
  future multi-tenant SaaS, storing every user's Garmin login server-side is a
  legal/security liability, so push is **droppable and never load-bearing**: the in-app
  plan/calendar is the source of truth, and a FIT/iCal export is the no-push fallback.

The adapter seam (`app/integrations/base.py`) makes this a config/implementation swap, not
a redesign:

- `IntegrationAdapter` is a `Protocol` exchanging provider-neutral types
  (`ActivitySummary`, `RecoverySnapshot`, `Observation`, `PushResult`): `push_plan` (with
  `dry_run`), `pull_activities`, `pull_recovery`, plus observation-store methods
  (`pull_and_store_observations`, `store_observation`) and sync cursors
  (`get/set_sync_cursor` per `(user, stream)`). Garmin implements it in
  `app/integrations/garmin/` (`adapter.py` picks Personal API vs unofficial per config).
- Known quirks owned by the adapter: 429 backoff, session expiry, grams→kg, missing
  fields (are `None`, never fabricated), arbitrary-exercise → Garmin enum resolution
  (fuzzy name match → category fallback), two-way conflicts (did something else /
  edited on watch) resolved as **unmatched observations, which are stored, never
  dropped** — they feed the profile even when they don't match a planned session.
- **Deep analysis on sync:** when a source is connected, the pull performs comprehensive
  analysis of the workout history, not just ingestion — exercise frequency/preferences,
  equipment usage, volume and intensity metrics (sets/session, e1RM from working sets),
  training patterns (schedule, consistency, progression), anomaly detection. Results feed
  the AthleteProfile as inferred traits with confidence scores and evidence citations —
  and when the analysis pass is done, the coach posts a message in the main chat
  conversation summarizing what it learned (`app/coach/feed.py`), so the user is told
  rather than left wondering.

## 12. Exercise database

`free-exercise-db` (yuhonas/free-exercise-db, Unlicense) is the base list. Its pictures
and instruction text were copied from elsewhere and are not free to use, so only its facts
are kept (packages/exercise-db/README.md). It is enriched into `packages/exercise-db/seed_exercises.json`: **761 exercises** spanning every
movement pattern and all selectable equipment, each tagged with `movement_pattern`
(squat | hinge | horizontal_push | vertical_push | horizontal_pull | vertical_pull | lunge |
carry | rotation | core | isolation), `unilateral`, normalized equipment buckets, and a
Garmin two-level enum mapping (`garmin_category` + `garmin_exercise_name`, resolved at push
time; `garmin_exercise_name` is `null` on auto-enriched entries → fuzzy match → category
fallback, so every exercise pushes cleanly). Cardio/stretching dropped; **35 hand-curated
entries** in `curated_exercises.json` win verbatim over auto-enriched collisions at
generation time. The planner consumes `primary_muscles`, `secondary_muscles`, `equipment`,
`mechanic`, `level`, `force` via the catalog loader `app/data/exercise_db.py`
(`ExerciseCatalog`: by id, by movement pattern, filtered by available equipment; body-weight
always available). Calisthenics progression links are a future addition.

Regenerating the catalog (fetch upstream → re-enrich seed) is a dev workflow — see the
`exercise-db` skill in `.vibe/skills/`.

## 13. Frontend

- React + Vite web app (`apps/web`: React 18, Vite 6, `vite-plugin-pwa`), dark-mode,
  mobile-first, shipped today as a **self-hosted PWA** (service worker via Workbox,
  `navigateFallback`); the **Capacitor-wrapped store app** (App Store / Google Play) over
  the same build is §16 step 8. Native capabilities will phase behind the device adapter
  seam (§6): push notifications for nudges first, then on-device health reads (HealthKit /
  Health Connect). Plain CSS (`styles.css`), TypeScript strict.
- **Navigation** — bottom tab bar: **Today · Plan · Coach · You**. Terse copy, numbers before
  words, one primary action per screen, details in bottom sheets; transient feedback as toasts.
  One shared client store (`src/store.tsx`) loads plan, profile, readiness and status once and
  refreshes in the background; the cached plan renders instantly.
- **Today** (home) — plan position (week N of M), today's session with one-tap logging (or rest
  day + next session), readiness check-in as 1–5 tap scales (`POST /readiness`,
  `GET /readiness/today`), this-week strip, **weekly volume per muscle** (performed vs planned
  hard sets from `GET /plans/{id}/report`: `by_week` + `completed_by_week`), adherence and
  recovery baselines, and a "Needs you" list (steerable traits to confirm, queued logs, failed
  Garmin sync, budget near cap) shown only when non-empty.
- **Plan** — weeks as collapsible cards (current week open), session rows expanding to
  exercises; Log is primary, the rest in a menu (workout details, done as prescribed, move,
  skip, send to Garmin). **Workout details** (tap a session's exercise list, or the menu) is
  the only place rest shows: rest between sets and before the next exercise, intensity, tempo,
  estimated minutes, and the rest the watch recorded. Plan menu: review progress (adapt preview/apply), send plan to Garmin, import from
  Garmin (ingest + pull), shift schedule (`POST /plans/{id}/slide`).
- **Coach** — the single interaction surface for coaching; replies render markdown; plan-diff
  proposals render as preview cards (apply is version-checked → 409 shows "plan changed");
  a thin status line for "coach offline" (no key / network) and "budget reached" (429). On open
  it loads the main conversation (`GET /chat/messages`), so coach-initiated messages — the
  post-pull review and the Garmin analysis-done notice — appear in the thread.
- **You** — the structured profile's fixed category cards (§5), each field tagged with its
  source (You / Data / Guess / Default) and editable as a `declared` trait
  (`POST /profile/traits` on the field's trait key): "Not known yet" with a one-tap answer
  for each `unknown` field (chips for choices, gym presets for equipment); "To confirm"
  (steerable candidates from `to_confirm` → active / rejected); Goals; Schedule; Equipment
  (gym preset chips, then per kind a Prefer / Have / Never control: a hand-picked list
  becomes the matching preset or custom); Exercises (liked / disliked / never chip lists
  with a catalog search, `GET /exercises?q=`; one exercise lives in one tier; comfort zone
  read-only); Capabilities (experience, each family's rung with its evidence, tap to set
  your rung on that ladder or go back to what the data shows; the unknown families one tap
  away; e1RM); Body and health; Coaching style (push / novelty / explanation dials with what
  each level means); Recovery and Training history (measured, read-only). The pickers'
  vocabularies come from `GET /profile` `options` (equipment kinds and presets, style
  meanings, ladder rung names), so the screen and the coach never drift. "All facts"
  (collapsed) keeps every raw trait grouped by `categories` with a confidence bar and an
  "i" for provenance, the type-aware editor (stored as `declared`), delete (rejected, never
  resurrected) and "Add a fact". Settings live here: coach model
  status + budget + usage (`GET /usage`), Garmin status, developer tools (copy conversations,
  wipe data).
- **Offline** — service worker caches the shell; the plan is cached in local storage and
  the calendar renders read-only from cache; a visible "coach offline" state. One
  exception: **manual logs are queued locally (IndexedDB, `src/offlineQueue.ts`) and synced
  on reconnect, manual wins** — gym connectivity is the weak point and manual logs are the
  highest-trust data. No other offline writes.

## 14. Stack & deployment

| Concern | Choice |
|---|---|
| Frontend | TypeScript (strict), React 18, Vite 6, PWA (`vite-plugin-pwa`); Capacitor store wrapper planned (step 8) |
| Backend | Python 3.12 (`.python-version`, `uv.lock`), FastAPI, uv; `package = false` |
| LLM | `LLMGateway` over Anthropic / Google / Mistral, task-routed by tier (`app/llm/routing.py`); Mistral keys/billing/EU endpoint managed in Mistral Studio — ops console only, never the agent runtime (§8) |
| Data | Postgres (deploy, `pgvector/pgvector:pg16` image; pgvector columns for RAG embeddings slot in later) · SQLite (dev) · in-memory (tests) |
| Repository | one seam: JSON-document store keyed by id (`app/data/repository.py` + `repository_sql.py`); `memory://` / `sqlite://` / `postgresql://` selected by `DATABASE_URL` |
| Background work | in-process asyncio scheduler in the API lifespan (`app/scheduler.py`): daily ~6am Garmin pull → fold Actuals (version-checked) → crystallize → post-pull review; manual pulls on demand. A separate worker container is a later option, not current |
| Deploy | Docker Compose (Coolify-friendly): `db`, `api`, `web` — the web nginx proxies `/api/` to the API and injects `Authorization: Bearer $APP_TOKEN`; a green, tagged release on `main` deploys to Coolify after a maintainer approves it; previews run on their own server with a throwaway store and Garmin push off |
| Optional deps | uv extras: `llm` (provider SDKs), `garmin` (unofficial push), `garmin-personal-api` (official read), `db` (psycopg + pgvector); lazily imported where used |

**Deployment & tenancy path** — one codebase, two postures:

- **Self-hosted v1 (today):** `docker compose up --build` via
  Coolify (or plain locally). The API is protected by a single shared bearer token
  (`APP_TOKEN`; fail-closed when set, open only from localhost when unset —
  `app/auth.py`); the DB port is never exposed; HTTPS once exposed beyond localhost
  (Coolify proxy; Tailscale for access). SQLite (dev default) or Postgres (compose) both
  work behind the same `DATABASE_URL`.
- **Hosted multi-tenant SaaS (later, same images):** EU VPS (GDPR), HTTPS, account-based
  auth swapped into the `AuthProvider` seam, per-user secrets (Garmin tokens, optional BYOK
  LLM key) encrypted at rest — Studio Secrets Manager or encrypted DB rows — per-user LLM
  budget caps. Your own data migrates with `export_session` plus an import path.
  Pricing/tiering is deliberately out of scope until then — the per-user cost meter already
  collects the data a pricing model would need.

Configuration (environment / `services/api/.env`, template `services/api/.env.example`):
`APP_ENV`, `TZ`; `APP_TOKEN`; `DATABASE_URL`; `LLM_PROVIDER` + one of
`ANTHROPIC_API_KEY` / `GOOGLE_API_KEY` / `MISTRAL_API_KEY`; `LLM_MONTHLY_BUDGET_USD`
(per-user cap, `0` = no cap); `GARMIN_PERSONAL_API_KEY` (read) and
`GARMIN_EMAIL`/`GARMIN_PASSWORD`/`GARMIN_TOKENSTORE` (push), `GARMIN_PUSH_ENABLED`
(`false` on PR previews: every push is refused with the reason, reads still work; `/healthz`
reports it and the store kind); context-budget
(`CONTEXT_TOKEN_BUDGET`, `COMPACTION_TURN_THRESHOLD`, `RECENT_TURNS_VERBATIM`) and
`LLM_TIMEOUT_SECONDS` knobs. The web app takes `VITE_API_URL` (build arg in deploy, env in
dev — default `http://localhost:8080`).

## 15. Safety & privacy

- Pain vs injury triage nudges caution; the coach is not a medical device and says so.
- Health data is sensitive: device-max locality (§6) is the privacy posture; per-source
  consent, cascade delete of traits/observations, export. The LLM sees only the bounded,
  derived context.
- Secrets server-side only; never raw passwords in stores (in SaaS: encrypted at rest,
  per-user scoped). `.env`, `data/`, and Garmin tokenstores are git-ignored.
- LLM-level moderation/guardrailing (Studio governance) is enabled on the production key at
  SaaS time — a complement to the deterministic pain screen, never a replacement for it.
- **Store compliance** (Capacitor store app, step 8): Apple HealthKit rules — health data
  is never used for advertising and never sold, strict purpose strings + HealthKit
  entitlement; Google Play health-data / data-safety declarations and restricted
  permissions; privacy "nutrition labels" on both stores.
- **GDPR at SaaS time:** health data is Art. 9 special-category data — EU-only hosting,
  explicit consent flow, 18+ gate, cascade delete + export (§6). Sign in with Apple if
  any other social login is ever offered on iOS.
- IP: emulate methodology and voice, cite sources, never reproduce proprietary programs.

## 16. Build order

Status: **steps 1–6 are in the code** (merged via PRs #1–#4 plus follow-ups on `main`),
with a green unit test suite (`services/api/tests/`) and live LLM/Garmin integration tests
(`services/api/tests/integration/`, run with real keys by the maintainers). Step 7's
knowledge layer is complete: cited answers over approved packs in the chat spine, and
weekly bounded synthesis into the curation gate with a review/promote API. Steps 8–9
remain.

1. **Tenant/auth seam + repository + `APP_TOKEN`** — the app runs protected; every row
   keyed by `user_id`; the seam that later becomes SaaS accounts. *(done)*
2. **Garmin both directions + the timeline** — read (Personal API) and push (unofficial,
   self-host only) behind `IntegrationAdapter`; observation store, sync cursors, unmatched
   activities stored not dropped; health samples; bounded backfill; daily scheduled pull.
   *(done)*
3. **Plan + validator + planner + calendar + logging** — versioned plan, typed diffs,
   safety validator as single verdict, planner, calendar UI, session logging with the
   offline queue. *(done)*
4. **Chat spine + `LLMGateway` seam** — one chat surface, tool-driven (`get_plan`,
   `propose_plan_change`, …), every proposal validated by the safety validator; keyless
   chat is refused (503) and the UI shows an explicit unavailable state.
   *(done)*
5. **Profile v1 — the core** — deterministic feature extraction (physical + mental-state
   inputs), trait governance with the confidence ladder and decay, read-only "what I
   see" view; `PlanningInputs` calibration bridge into the planner; data-first onboarding
   with confirm/correct and conflict surfacing. *(done — engine + profile screen with
   confirm/correct/delete; chat reads it via the `get_profile` tool)*
6. **Loops on the profile — the core** — readiness/mental-state-aware short loop;
   medium loop (post-pull scheduled + manual trigger); long loop; evidence trails on every
   diff. *(done)*
7. **LLM synthesis + Knowledge Packs wired into chat** — bounded periodic synthesis,
   curation gate, RAG over cited sources in the chat spine. *(modules + packs + tests done;
   chat spine grounded in approved packs with numbered citations; weekly bounded
   synthesis scheduled into the persisted curation gate, reviewed and promoted via
   `/knowledge/*` — done; a review screen in the app is a follow-up)*
8. **Capacitor shell + store compliance** — wrapped store app over the same web build,
   native push, HealthKit/Health Connect on-device reads behind the device adapter seam,
   purpose strings, privacy labels, consent UI.
   *(shell done: Capacitor 8 iOS/Android projects in `apps/web/ios|android` over the same
   bundle (`npm run build:native`), sign-in through the system browser with a
   private-scheme return and the provider's native client, Android build check + debug APK
   in `native.yml`; see `docs/native.md`)*
9. **SaaS-ization** — account auth swapped into the seam, per-user encrypted secrets and
   budget caps, EU hosting, `export_session` + import migration, delete/consent surface.
   *(groundwork done: `app/tenancy.py` carries the acting user so every LLM call is
   metered to them; conversations are stored per user (`conversation_key`, the owner keeps
   bare ids); the scheduler runs its daily work per user; the server's Garmin login is the
   owner's only (other athletes get Garmin through the official developer program);
   knowledge review and debug dumps are owner-only; `tests/test_tenancy.py` pins
   two-user isolation. Account sign-in: `app/auth_oidc.py` (`OIDC_ISSUER` set → ZITADEL
   JWTs checked offline, identities mapped to users via `accounts`; the owner's identity
   opens the existing data), web sign-in screen + sign out, `docs/auth.md`. Coaching
   allowance: `app/coach/allowance.py` (tiers owner/trial/coach/free per `Membership`,
   a monthly share of LLM spend per tier, background work pauses first, a ceiling for all
   members together; the gateway refuses past it), owner admin API `/admin/*`, a
   "Coaching this month" row for members, `docs/cost-control.md`. Your data: `GET
   /me/export` (everything as one JSON file) and `DELETE /me` (erase; a tombstone keeps
   the sign-in mapping and tier so the trial isn't restarted), Settings → Your data;
   consent: `app/coach/consent.py` (members agree to the current privacy notice after
   sign-in; until then every route but sign-in, consent and their own data is 403
   `consent_required`), consent screen + privacy notice in the web app. The OK can be
   taken back any time (`DELETE /me/consent`, "Stop using my data"): routes are 403 again
   and the scheduler skips the person, data kept. Notice + public `privacypolicy.html` carry
   the AI transparency statement Garmin's developer agreement §15.10 asks for; public
   landing page `/welcome/` (waitlist sign-ups listed in Admin; `about.html` forwards to it); the Garmin application is in `docs/garmin-program.md`. Plan: the
   "Multi-user accounts and cost control plan" doc.)*

Each step ships green and leaves the app usable; tests are defined alongside each step
(no mocks: unit tests for deterministic components + real LLM/Garmin integration tests in
`services/api/tests/integration/` — see the `llm-eval` and `dev-workflow` skills in
`.vibe/skills/`).

## 17. Risks

- **Garmin unofficial path breaking** (rate limits, session expiry, ToS drift) — the
  capability seam makes a later replacement (Terra/aggregator when the official program
  reopens) an adapter swap.
- **Over-claiming from thin data** — confidence ladder; one observation never moves a plan.
- **Circular inference** (measuring the plan against itself) — source-aware confidence
  discounting; prefer out-of-plan evidence (§5).
- **e1RM garbage in** — qualifying-set rules, N-set minimum, confidence, never auto-load
  off low-confidence estimates.
- **Summary drift** — episodic store is ground truth; the profile is derived and rebuildable.
- **Stale knowledge** — curation gate with dated, versioned sources.
- **SaaS credential custody** — per-user Garmin logins on the operator's server are a
  liability; push stays out of the hosted version until a compliant path exists (adapter
  swap, §11).
- **Store review** — health-data apps get rejected without proper purpose strings,
  entitlements, and labels; HealthKit approval is not guaranteed (§15).
