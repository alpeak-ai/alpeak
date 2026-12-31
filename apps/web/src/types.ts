/** One set of a logged exercise, when its sets weren't all the same. */
export interface SetDone {
  reps?: number | null
  weight_kg?: number | null
  duration_seconds?: number | null
}

export interface Actual {
  sets: number | null
  reps: number | null
  weight_kg: number | null
  rpe: number | null
  /** Rest actually taken after this set (from the Garmin watch). */
  rest_seconds?: number | null
  /** How long a timed set lasted, in seconds. */
  duration_seconds?: number | null
  /** Sets skipped (live workout or log review), and why. */
  skipped_sets?: number | null
  skip_reason?: string | null
  /** Liked doing it, or not (the log's thumbs); null: not said. */
  liked?: boolean | null
  performed_at: string | null
  source: string
  /** Every set in order, when they weren't all the same (reps and weight_kg: the heaviest's). */
  each_set?: SetDone[] | null
}

/** One step of the plan's decision trace: the rule that fired, what it decided (`kind`)
 * and why, in plain coaching words. The evidence is behind GET /rulebook/rules/{rule}. */
export interface Why {
  rule: string
  kind: string
  text: string
  facts?: Record<string, string | number | boolean>
}

/** A rule with the claims and checked sources behind it (the "Why?" sheet's evidence). */
export interface RuleEvidence {
  rule: { id: string; title: string; basis: 'evidence' | 'consensus' | 'convention' | 'preference' | 'safety'; note?: string | null }
  claims: { id: string; title: string; statement: string; certainty: 'low' | 'moderate' | 'high'; evidence_level: string; sources: string[] }[]
  sources: { id: string; citation: string; url: string; doi?: string | null; kind: string; finding: string }[]
}

/** A rule the coach's answer rested on (it read the plan's decision trace). */
export interface ChatReason {
  rule: string
  title: string
  basis: string
}

export interface ExerciseOption {
  exercise_id: string
  display_name: string
}

export interface Prescription {
  id: string
  exercise_id: string
  display_name: string
  sets: number
  rep_low: number | null
  rep_high: number | null
  /** Timed work: each set / interval lasts this many seconds (instead of reps). */
  work_seconds?: number | null
  /** A rest the coach stated for this exercise; already applied to the rests below. */
  rest_override_seconds?: number | null
  /** Rest between sets; for a superset / circuit, after each round. */
  rest_seconds: number | null
  /** Rest before the next exercise (inside a superset / circuit: the pause before the next
   * exercise of the round, 0 = straight into it); null = last exercise. */
  rest_after_seconds?: number | null
  intensity_type?: string
  intensity_value?: number | null
  /** Its reps (or seconds) are for each side. */
  per_side: boolean
  /** A timed set done on one side, then as long on the other. */
  switch_sides?: boolean
  /** "dumbbell" / "kettlebell": weights on it are for ONE implement, not the pair; null = whole load. */
  load_per?: 'dumbbell' | 'kettlebell' | null
  /** Done with ONE dumbbell or kettlebell (goblet squat, one-arm row): "a 14 kg dumbbell". */
  one_implement?: boolean
  /** Its weight is optional (a Russian twist, a pull-up, a weighted exercise done for time):
   *  "Add weight" is offered. */
  can_add_weight?: boolean
  /** Done at a spot others may be using (machine, cable, barbell rack or bench). */
  needs_station?: boolean
  /** What to have at hand before starting it ("dumbbell", "bench"); lib/equipment.ts says it. */
  equipment?: string[]
  superset_group: string | null
  notes: string | null
  tempo: string | null
  actuals: Actual[]
  /** A corrected log: the exercise planned in this slot (the slot names what was done). */
  planned_exercise_id?: string | null
  planned_display_name?: string | null
  /** Garmin records the athlete's own numbers replaced (restored if the log is deleted). */
  replaced_actuals?: Actual[]
  /** An exercise added to the session when it was logged. */
  added_in_log?: boolean
  /** Why the planner picked and dosed it (decision trace). */
  why?: Why[]
  /** The weight to start at, when the coach knows one (kg; per implement when load_per is set). */
  start_kg?: number | null
  /** A first guess at the weight, worked out for the athlete, when nothing is known yet (load.first_guess.v2): shown as a guess, never a measurement. */
  guess_kg?: number | null
  /** Where start_kg comes from: your history, the weights you gave, or your last workout. */
  start_from?: 'measured' | 'declared' | 'last_workout' | null
  /** Bodyweight work: the step easier / harder to switch to in the workout, if any. */
  easier?: ExerciseOption | null
  harder?: ExerciseOption | null
  /** Short hard efforts on cardio: the time between sets is easy moving, not a rest. */
  keep_moving?: boolean
  /** Easy steady cardio (a brisk walk, the bike at an easy pace): after lifting, offered
   * once the workout is done, never a set in the live workout (see afterWorkout). */
  steady_cardio?: boolean
  /** What to lift, in plain words: "Start at 40 kg · 2–3 reps in reserve", "Pick a
   * weight you could lift 2 to 3 more times than the reps shown", "Bodyweight", "Hold steady
   * for 30 s". */
  cue?: string | null
  /** The effort on its own: "2–3 reps in reserve" (null when there's no target). */
  effort?: string | null
  /** A weighted exercise with no starting weight yet (the cue says how to pick one). */
  needs_weight?: boolean
}

/** A main lift of the plan for "Set starting weights": the weight × reps the athlete usually
 * does, and the weight the plan starts it at. */
export interface KnownWeight {
  exercise_id: string
  display_name: string
  load_per?: 'dumbbell' | 'kettlebell' | null
  one_implement?: boolean
  weight_kg: number | null
  reps: number | null
  /** declared (you gave it) | measured (from your workouts) | null (not known yet) */
  source: 'declared' | 'measured' | null
  start_kg: number | null
}

export interface KnownWeightsOut {
  lifts: KnownWeight[]
  /** Upcoming workouts whose starting weights changed (after a save). */
  updated?: number
}

export interface Session {
  id: string
  date: string
  focus: string
  status: string
  prescriptions: Prescription[]
  /** A one-off session outside the planned schedule (an extra workout, or one logged after the fact). */
  ad_hoc?: boolean
  /** The warm-up, working sets and every prescribed rest, in minutes. */
  estimated_minutes?: number
  /** How much of `estimated_minutes` the warm-up and lighter sets take, in seconds. */
  warm_up_seconds?: number
  /** The general warm-up before the first lift; null when there is none today. */
  warm_up?: WarmUp | null
  /** Lighter sets before the lifts that get them, by prescription id. Never logged. */
  lighter_sets?: Record<string, LighterSet[]>
  /** The live workout's warm-up: done (true) or skipped (false); null when not known. */
  warm_up_done?: boolean | null
  /** What the last plan change did to it; null when it is as built. */
  change?: SessionChange | null
  /** Why the session looks the way it does (decision trace). */
  why?: Why[]
  /** Said once, on the next workout: "Weights set from your last workout". */
  load_note?: string | null
}

export interface WarmUpStep {
  exercise_id: string
  name: string
  seconds: number
  per_side: boolean
  kind: 'cardio' | 'move'
}

export interface WarmUp {
  minutes: number
  steps: WarmUpStep[]
  why?: Why[]
}

export interface LighterSet {
  kg: number
  reps: number
  /** The rest after it (longer after the last one, before the working sets). */
  rest_seconds?: number
}

export interface Week {
  index: number
  is_deload: boolean
  note: string | null
  sessions: Session[]
  /** Short stretching workouts on rest days; not counted as workouts. */
  mobility?: Session[]
  /** Brisk walks between the workouts (switch walks), and the minutes the week aims for. */
  walks?: Session[]
  walk_minutes?: number | null
}

/** An exercise new to the athlete this block (novelty budget), for the block-start card. */
export interface NewExercise {
  exercise_id: string
  display_name: string
  /** stalled | stale | gap | undertrained | stretch | swap */
  need: string
  text: string
  replaces_id?: string | null
  replaces_name?: string | null
  /** A chosen change (counts against the block's budget), not a slot the plan had to fill. */
  budgeted: boolean
  status: 'pending' | 'kept' | 'vetoed'
}

export interface Block {
  id: string
  name: string
  goal: string
  weeks: Week[]
  novelty?: NewExercise[]
  /** Block-level decisions: goal, frequency, days, length, deload (decision trace). */
  why?: Why[]
}

export interface Plan {
  id: string
  title: string
  discipline: string
  blocks: Block[]
  /** Commitments ahead the plan works around (sports, days off). */
  events?: PlannedEvent[]
  version: number
  /** "I'm sick" since this day; null when not sick. */
  sick_since?: string | null
  /** A busy stretch keeping what they've built: a few short workouts a week. */
  keep?: KeepStretch | null
}

export interface KeepStretch {
  since: string
  per_week: number
  dropped?: string[]
}

export type EventIntensity = 'easy' | 'moderate' | 'hard'

/** Something coming up the plan works around: a sport, or days the athlete can't train. */
export interface PlannedEvent {
  id: string
  date: string
  end_date: string | null
  activity: string
  minutes: number | null
  intensity: EventIntensity
  muscles: string[]
  unavailable: boolean
  /** Same id on every week of a weekly event. */
  series: string | null
  note: string | null
  /** Away, still training: the equipment they'll have there ("body only" = none). */
  equipment?: string[] | null
  /** Short on time: each workout fits in this many minutes. */
  max_minutes?: number | null
}

export interface PlannedEventIn {
  activity: string
  date: string
  end_date?: string | null
  minutes?: number | null
  intensity?: EventIntensity
  unavailable?: boolean
  every_week?: boolean
  /** Away, still training: what they'll have there. */
  kit?: AwayKit[] | null
  /** Short on time: each workout fits in this many minutes. */
  max_minutes?: number | null
}

export type AwayKit = 'full_gym' | 'dumbbells' | 'bench' | 'machines' | 'cables' | 'bands' | 'nothing'


/** One workout a change touches, as a card lists it. */
export interface ChangedWorkout {
  session_id: string
  date: string
  focus: string
  lines: string[]
  tag: ChangeTag
}

export type ChangeTag = 'lighter' | 'harder' | 'moved' | 'skipped' | 'changed'

/** What the last plan change did to a workout. */
export interface SessionChange {
  lines: string[]
  /** The facts behind the lines (a move keeps the day it came from). */
  items?: { kind: string; day_from?: string | null }[]
  tag: ChangeTag
  at: string
}

/** The coach writes the weeks in the background: the result comes in the chat. */
export interface PlannedEventOut {
  plan: Plan
}

export interface Usage {
  model: string
  feature: string
  tokens_in: number
  tokens_out: number
  cost_usd: number
  offline: boolean
}

export interface ChatResponse {
  conversation_id: string
  reply: string
  flags: string[]
  plan_id: string | null
  created_plan: boolean
  usage: Usage
  /** The plan change the coach made with this reply: checked and saved already
   *  (`applied`), shown as a card with Undo. */
  plan_diff: AdaptPreview | null
  /** Curated Knowledge Pack entries the reply cites, numbered as its [n] markers. */
  citations: Citation[]
  /** Suggested replies to this message. Empty → the client's static check-in chips. */
  quick_replies?: QuickReply[]
  /** Plan rules the reply explained from (the "Why?" chips under it). */
  reasons?: ChatReason[]
  /** Onboarding: the one question this reply asks, with its own tap answers. */
  question?: OnboardingQuestion | null
  /** Onboarding: the recap card once every answer is in. */
  recap?: OnboardingRecap | null
  /** What this turn stored, oldest first (their message, then the replies), with ids:
   *  the client swaps its own copies for these so the thread keeps the server's order. */
  messages?: ChatMessageOut[]
}

/** A suggested-reply chip: `send` posts the label; `apply` / `dismiss` act on the
 *  proposal card of the same message; `sync` runs the app's Sync; `open_today` opens
 *  Today (the plan's first workout on top); `undo` puts back the change the message
 *  tells about (a missed workout the coach moved), with `plan_id` and `version`. */
export interface QuickReply {
  label: string
  action: 'send' | 'apply' | 'dismiss' | 'sync' | 'open_today' | 'open_day' | 'undo' | 'open_away' | 'starter' | 'retry'
  plan_id?: string
  /** open_day: the day whose sheet opens on Today (YYYY-MM-DD). */
  day?: string
  /** open_away: the days to prefill (YYYY-MM-DD). */
  from?: string
  until?: string
  /** The plan version the change left (a later change can't be undone from here). */
  version?: string
  /** About the proposal card of the same reply: shown only while that card is open. */
  card?: boolean
  /** retry (this app only): the message to send again after the coach couldn't answer. */
  text?: string
}

/** One tap answer to an onboarding question. `keyboard`: opens the keyboard (typed
 *  answer), with `prompt` as the message box's hint; `opens`: opens that input instead
 *  ("equipment": the Equipment screen in Profile; "body": height and weight fields). */
export interface OnboardingChoice {
  value: string
  label: string
  /** What it means, in a line under it. */
  hint?: string | null
  keyboard: boolean
  prompt?: string | null
  opens: string | null
}

export interface OnboardingQuestion {
  step: string
  text: string
  choices: OnboardingChoice[]
  /** Toggles plus a Done button (with `preselected` on), instead of one tap. */
  multi: boolean
  preselected: string[]
  done_label: string
  number: number
  total: number
}

export interface OnboardingRecapItem {
  step: string
  label: string
  value: string
}

export interface OnboardingRecap {
  title: string
  items: OnboardingRecapItem[]
  plan: string
  why: string
  note: string
  build_label: string
}

/** GET /onboarding — the question to ask now, or the recap card. */
export interface OnboardingState {
  question: OnboardingQuestion | null
  recap: OnboardingRecap | null
  has_plan: boolean
  /** Questions answered so far, of `total` (Today's "Finish setting up"). */
  answered?: number
  total?: number
  /** Show the first-open welcome (Connect a health app / Skip for now). */
  welcome?: boolean
  /** Show the first-run tour of the tabs (a plan exists, not shown around yet). */
  tour?: boolean
  /** Every setup question on one card, with what is answered so far (no plan yet). */
  form?: OnboardingQuestion[]
}

/** A tap on an onboarding question (`answer`), a recap item (`ask`), Build (`build`), or
 *  the setup flow's answers at once (`form`). */
export interface OnboardingInput {
  kind: 'answer' | 'ask' | 'build' | 'form'
  step?: string
  values?: string[]
  answers?: Record<string, string[]>
  dumbbell_max_kg?: number
  /** Their own words follow as a message: don't build yet (that message builds). */
  hold?: boolean
  /** The first week they saw before signing in: the programme starts with it. */
  first_week?: ShownWorkout[]
}

/** A workout of the first week seen before signing in: its day (0 = Monday), its exercises. */
export interface ShownWorkout {
  weekday: number
  exercises: string[]
}

/** What the answers give before signing in (POST /setup/preview and /setup/first-week). */
export interface SetupPreview {
  recap: OnboardingRecap | null
  /** The first question still to answer (a setup step), when there is no recap. */
  missing?: string | null
  week?: Session[]
  /** The week the coach picked: `idea` in a sentence, what each workout of `week` builds, by its id.
   *  Null when it couldn't: `week` then only says which days. */
  first_week?: { idea: string; builds: Record<string, string>; workouts: ShownWorkout[] } | null
}

export interface Citation {
  n: number
  pack_id: string
  entry_id: string
  title: string
  source_id: string | null
  source_title: string | null
  source_author: string | null
  source_year: number | null
  url: string | null
  doi: string | null
}

export interface Budget {
  monthly_budget_usd: number
  month: string
  spent_usd: number
  remaining_usd: number
  reached: boolean
}

/** GET /healthz — server health: app version, LLM provider + keyless flag, database. */
/** GET /healthz: public, says only that the server is up and which version it runs. */
export interface Health {
  ok: boolean
  version: string
  database: string
}

/** GET /healthz/details: the owner's view of how this server is set up. */
export interface HealthDetails extends Health {
  app: string
  llm_provider: string
  llm_offline: boolean
  /** Which model does what right now (jobs on one model share a row). */
  llm_models?: { job: string; model: string; name: string }[]
  /** Where the model calls go, e.g. api.eu.mistral.ai. */
  llm_host?: string
  database_error?: string
  app_env: string
  auth_mode: string
  database_backend: string
  garmin_push_enabled: boolean
  debug_routes: boolean
}

/** GET /chat/status — is the coach available right now? (DESIGN.md §2.9/§8) */
/** This month's coaching allowance as the athlete sees it: a share, never dollars. */
export interface Allowance {
  tier: 'included' | 'owner' | 'trial' | 'coach' | 'free' | string
  state: 'ok' | 'low' | 'reached' | 'not_included' | string
  percent_used: number
  resets_on: string
  trial_ends_on: string | null
  message: string
}

export interface ChatStatus {
  available: boolean
  reason: 'ok' | 'no_llm_key' | 'budget_reached' | 'not_included' | string
  llm_offline: boolean
  budget: Budget
  allowance?: Allowance
}

export interface UsageSummary {
  total_usd: number
  event_count: number
  by_feature: Record<string, number>
  by_model: Record<string, number>
  tokens_in: number
  tokens_out: number
  month: string
  month_usd: number
}

export interface SyncResult {
  plan_id: string
  dry_run: boolean
  detail: string
  workouts: { session_date: string; status: string; detail: string; workout_id: number | null }[]
}

export interface ActualEntry {
  prescription_id: string
  sets?: number | null
  reps?: number | null
  weight_kg?: number | null
  rpe?: number | null
  duration_seconds?: number | null
  each_set?: SetDone[] | null
  /** Sets of it skipped in the live workout (sets 0: the whole exercise), and why. */
  skipped_sets?: number | null
  skip_reason?: SkipReason | null
  /** The exercise really done in this slot, when it wasn't the planned one. */
  exercise_id?: string | null
  /** Liked doing it, or not; left out: not said. */
  liked?: boolean | null
  /** Done on top of the plan ("Add an exercise" once the workout is done): the workout
   *  takes it, `exercise_id` says which. */
  added?: boolean
}

/** Why a set was skipped (one tap in the live workout). */
export type SkipReason = 'equipment' | 'pain' | 'too_hard' | 'not_for_me' | 'no_time'

export interface Learning {
  id: string
  type: string
  key: string
  value: string
  confidence: number
  status: string
  first_seen: string
  last_seen: string
}

export interface AdaptPreview {
  plan_id: string
  loop: string
  scope: string
  rationale: string
  ops: Record<string, unknown>[]
  applicable: boolean
  /** For the coach and logs only: never shown (plain words are in `blocked_why`). */
  rejected_reason: string | null
  new_issues: string[]
  /** The change as asked didn't fit; what this version does instead, and why. */
  adjusted?: string
  /** Not applicable: why, in plain words. */
  blocked_why?: string
  /** Plan version the preview was computed against; sent back on apply (compare-and-set). */
  expected_version: number | null
  /** Weeks written around their days: the day it's about, and each workout they change. */
  event?: PlannedEvent | null
  changes?: ChangedWorkout[]
  /** Cards saved before 2026-12-21 kept the changes on one option. */
  options?: { recommended?: boolean; changes?: ChangedWorkout[] }[]
  note?: string | null
  /** Sessions the change makes run past the athlete's usual workout length. */
  over_time?: OverTime[]
  /** A change to several workouts: the few lines the card leads with (what, where, time);
   *  each workout's rows open on demand. Empty for one workout. */
  summary?: string[]
  /** Saved in the plan already (coach changes are made, not offered); `expected_version`
   *  is then the plan's version after it. POST /plans/{id}/undo puts it back. */
  applied?: boolean
}

export interface OverTime {
  session_id: string
  day: string
  minutes: number
  window_minutes: number
  over_by: number
  drop_options: { prescription_id: string; exercise: string; saves_minutes: number; minutes_after: number }[]
}

export type IntegrationState = 'connected' | 'not_connected' | 'needs_attention' | 'coming_soon'

/** A data / workout provider on the Integrations page (GET /integrations). */
export interface Integration {
  id: string
  name: string
  /** 'workouts' | 'recovery' | 'send_workouts' */
  capabilities: string[]
  state: IntegrationState
  /** 'phone_app' (health permissions, native app) | 'garmin_consent' (Garmin's own
   *  consent page) | 'none' */
  connect_method: string
  summary: string
  last_sync_at: string | null
  last_sync_ok: boolean | null
  last_sync_detail: string
  can_disconnect: boolean
  can_send_workouts: boolean
  /** Syncs on its own (data in, plan changes out); off = only when they tap Sync. */
  auto_sync?: boolean
  /** Phone health stores: the one platform the app shows it on ('ios' | 'android'). */
  platform?: string | null
  /** The provider's own app by its full name ("Garmin Connect™"), when it names one. */
  app_name?: string
  /** That app's own icon, an address on this server ("/integrations/x/tile.png"). */
  app_icon?: string
  /** The brand to credit next to its data ("Garmin"); empty = none asked. */
  attribution?: string
}

export interface Integrations {
  providers: Integration[]
  /** The connected provider the plan's workouts are sent to, if any. */
  workout_target: string | null
  any_connected: boolean
  /** Syncing is part of a membership: on Free the list stays, nothing syncs. */
  membership_needed?: boolean
}

export interface IngestResult {
  start: string
  end: string
  observations_added: number
  detail: string
}

export interface PullResult {
  plan_id: string
  version: number
  activities_pulled: number
  matched_sessions: number
  actuals_written: number
  unmatched_activities: number
  rescheduled: number
  detail: string
  learnings_added?: number
}

/** One governed trait of the AthleteProfile (DESIGN.md §5) — GET /profile. */
export interface ProfileTrait {
  id: string
  user_id: string
  key: string
  value: unknown
  source: 'declared' | 'inferred_activity' | 'inferred_health' | 'inferred_chat' | 'derived' | string
  confidence: number
  evidence: string[]
  first_seen: string
  last_seen: string
  half_life: number | null
  status: 'candidate' | 'active' | 'stale' | 'superseded' | 'rejected' | string
  metadata: Record<string, unknown>
}

/** The calibration bridge profile → planner (DESIGN.md §9). */
export interface PlanningInputs {
  user_id: string
  days_per_week: number | null
  session_minutes: number | null
  experience_band: string | null
  volume_targets: Record<string, [number, number]>
  starting_loads: Record<string, number>
  e1rm_estimates: Record<string, number>
  avoid: string[]
  exercise_prior: string[]
  training_days: string[]
  weekly_sets_by_pattern: Record<string, number>
  undertrained_patterns: string[]
  ramp: number
  confidence: number
  detraining_flag: boolean
  acwr: number | null
  readiness_score: number | null
}

/** GET /profile — the assembled AthleteProfile as the Profile screen sees it (§13). */
export interface ProfileOut {
  user_id: string
  updated_at: string
  traits: ProfileTrait[]
  planning_inputs: PlanningInputs | null
  /** Keys worth a Yes/No: unconfirmed, user-steerable preferences only (session length,
   *  frequency, equipment, goals…). Hard facts and data inferences are never asked. */
  to_confirm?: string[]
  /** key → the plain Yes/No question for each `to_confirm` trait. */
  questions?: Record<string, string>
  /** key → about | preferences | history | strength | training | recovery | other. */
  categories?: Record<string, string>
  /** The fixed categories the coach plans from (DESIGN.md §5 structured profile). */
  structured?: StructuredProfile | null
  /** Keys of the traits no profile section shows (listed under "Other details"). */
  other_facts?: string[]
  /** What the athlete said to keep in mind that no field holds, as plain facts. */
  coach_notes?: CoachNote[]
  /** Vocabularies the You tab's pickers offer (equipment, presets, style meanings, ladders). */
  options?: ProfileOptions | null
}

/** One coach note ("Deadlift matters most"); removable on Profile. */
export interface CoachNote {
  id: string
  text: string
}

/** One capability ladder: rung names easiest first (app/coach/capability.py). */
export interface Ladder {
  key: string
  label: string
  /** Everyday name ("Pull-ups"); `label` is the movement-science one. */
  title?: string
  rung_names: string[]
  reps_based: boolean
}

export interface ProfileOptions {
  equipment_kinds: string[]
  equipment_presets: Record<string, string[]>
  /** dial (push | novelty | explanation) -> level -> what it means. */
  style_meaning: Record<string, Record<string, string>>
  ladders: Ladder[]
}

/** Per-family capability: measured from history or declared ("I can do 10 pull-ups"). */
export interface RungInfo {
  rung: number
  rung_name?: string
  of?: number
  exercise?: string
  best_reps?: number | null
  best_e1rm_kg?: number | null
  reps?: number | null
  sessions?: number
  last?: string
  recent?: boolean
  trend?: string
  ready?: boolean
  source?: 'measured' | 'declared'
}

/** GET /exercises?q= — catalog name search for the exercise pickers. */
export interface ExerciseSuggestion {
  id: string
  name: string
  equipment: string | null
}

/** GET /exercises/{id}: how to do it (a few steps, one cue). */
export interface ExerciseHowTo {
  id: string
  name: string
  steps: string[]
  cue: string | null
  mistake?: string | null
  feel?: string | null
  /** Which way the palms face, where the hands could go more than one way. */
  grip?: string | null
}

export type FieldSource = 'declared' | 'measured' | 'inferred' | 'default' | 'unknown'

/** One structured-profile field: its value, where it came from, and the trait key a
 *  correction is written to (POST /profile/traits). `unknown` = "Not known yet". */
export interface ProfileField<T = unknown> {
  value: T | null
  source: FieldSource
  trait_key: string | null
  confidence: number | null
}

export interface StructuredProfile {
  goals: { primary: ProfileField<string>; secondary: ProfileField<string[]>; target_event: ProfileField }
  schedule: {
    days_per_week: ProfileField<number>
    training_days: ProfileField<string[]>
    session_minutes: ProfileField<number>
    /** A time of day they said ("evening"), or the window learned from when their workouts
     *  started ({ weekdays: "18:00-19:30", weekend: "09:00-10:30" }). Missing on older servers. */
    training_time?: ProfileField<string | { weekdays?: string; weekend?: string }>
    planned_events: ProfileField<unknown[]>
  }
  /** Three tiers: preferred ranks first, available is the limit, never is a hard exclusion. */
  equipment: {
    preset: ProfileField<string>
    available: ProfileField<string[]>
    preferred: ProfileField<string[]>
    never: ProfileField<string[]>
  }
  exercises: {
    liked: ProfileField<string[]>
    disliked: ProfileField<string[]>
    never: ProfileField<string[]>
    comfort_zone: ProfileField<string[]>
  }
  capabilities: {
    experience_level: ProfileField<string>
    strength: ProfileField<Record<string, number>>
    /** family -> rung info; corrections go to declared_capabilities. */
    rungs?: ProfileField<Record<string, RungInfo>>
    /** Family labels with no history and no word from the athlete. */
    unknown_families?: ProfileField<string[]>
  }
  body: Record<'age' | 'sex' | 'body_mass_kg' | 'injuries' | 'soreness' | 'limitations', ProfileField>
  recovery: Record<'hrv_baseline_ms' | 'rhr_baseline_bpm' | 'sleep_baseline_hours' | 'readiness' | 'life_load', ProfileField>
  history: Record<
    'sessions_per_week' | 'weekly_sets_by_pattern' | 'undertrained_patterns' | 'consistency' | 'activity_mix' | 'endurance' | 'races' | 'lifetime',
    ProfileField
  >
  /** low | moderate | high; moderate by default. */
  coaching_style: { push: ProfileField<string>; novelty: ProfileField<string>; explanation: ProfileField<string> }
  /** Dotted paths of steerable fields nobody answered yet ("equipment.available"). */
  unknown: string[]
}

/** One message of the main conversation (GET /chat/messages) — includes coach-posted
 *  messages such as the post-pull review and the Garmin analysis-done notice. */
export interface ChatMessageOut {
  id: string
  conversation_id: string
  role: string
  content: string
  created_at: string
  tokens_in: number | null
  tokens_out: number | null
  /** Answers to tap under a message the coach posted on its own (a check-in). */
  quick_replies?: QuickReply[] | null
  /** The change card of a coach reply, kept with it (absent from an older server). */
  card?: AdaptPreview | null
}

/** GET /plans/{id}/report — per-week per-muscle hard sets (planned + performed), validator
 *  issues and soft advisories. Week keys are Week.index. */
export interface PlanReport {
  plan_id: string
  version: number
  by_week: Record<string, Record<string, number>>
  completed_by_week: Record<string, Record<string, number>>
  issues: string[]
  advisories: string[]
}

export type SyncStageStatus = 'pending' | 'running' | 'done' | 'warning' | 'error' | 'skipped'

/** A sync run the UI follows live (GET /sync/jobs/latest). */
export interface SyncJob {
  id: string
  /** 'sync' is the one two-way Sync; 'import' a pull alone (the scheduled one). */
  kind: 'sync' | 'import' | 'push'
  trigger: 'manual' | 'scheduled'
  state: 'running' | 'succeeded' | 'partial' | 'failed'
  stages: { key: string; label: string; status: SyncStageStatus; detail: string; done: number; total: number }[]
  summary: string
  error: string | null
  warnings: string[]
  started_at: string
  finished_at: string | null
  /** Set when the push sends one workout rather than the plan's window. */
  session_id?: string | null
  /** Where workouts go, by the app's name ("Garmin Connect™"); absent from older servers. */
  target?: string
  /** The workouts it brought in, newest first (absent from older servers). */
  activities?: SyncActivity[]
}

export interface SyncActivity {
  name: string | null
  sport: string | null
  kind: string
  day: string
  minutes: number | null
  /** The provider's name, e.g. "Garmin". */
  source: string
  /** The device that recorded it, when the provider says (absent from older servers). */
  device?: string | null
}

/** A workout that came in from a watch or phone (GET /activities). */
export interface Activity {
  id: string
  source: string
  source_name: string
  /** The device that recorded it, when the provider says (absent from older servers). */
  device?: string | null
  day: string
  start: string
  name: string | null
  sport: string | null
  kind: string
  minutes: number | null
  /** The plan workout it counted as. */
  session_id: string | null
  /** Its minutes add to the week's walking minutes (absent from older servers). */
  moving?: boolean
  /** Outside the plan: the next plan workout (that day or the next) training muscles it worked. */
  overlap: { session_id: string; muscles: string[] } | null
  /** The plan workout it made lighter when it came in: the workout's Why line, and the
   *  plan version Undo needs (absent from older servers). */
  eased?: { session_id: string; text: string; undo_version: number | null } | null
}

/** GET /plans/{id}/forecast — per-lift forecasts vs actual (DESIGN.md §9 forecasts). */
export interface ForecastWeek {
  index: number
  deload: boolean
  low: number
  mid: number
  high: number
  weight_low: number
  weight_mid: number
  weight_high: number
}

export interface LiftForecast {
  exercise_id: string
  display_name: string
  reps: number
  rir: number
  basis: 'own' | 'blend' | 'prior'
  rate_pct_per_week: number
  baseline_e1rm: number
  weeks: ForecastWeek[]
  why: { rule: string; kind: string; text: string }[]
}

export interface LiftStatus {
  exercise_id: string
  lift: string
  status: 'ahead' | 'inside' | 'below' | 'no_data' | 'not_started'
  text: string
  week?: number
  actual?: number
  actual_set?: string
  weeks_below?: number
  causes?: string[]
}

export interface ForecastReview {
  exercise_id: string
  lift: string
  verdict: 'ahead' | 'inside' | 'below' | 'no_data'
  text: string
}

/** What the plan after this one looks like as things stand, from this one's last week on
 *  (GET /plans/{id}/next). */
export interface ComingExercise { exercise_id: string; name: string; from_kg: number | null; each: boolean }

export interface NextPlanPreview {
  title: string
  first_workout: string
  weeks: number
  workouts_a_week: number
  minutes: number | null
  /** Exercises new to them, with the weight they start at (null without one). */
  new: ComingExercise[]
  /** Main exercises that go on: also the weight by its last hard week, when that's a real step up. */
  lifts: (ComingExercise & { to_kg: number | null })[]
  /** Its last hard week, when those weights are reached; a lighter one may follow. */
  hard_until: number
  /** What their answers about this plan change in it, in sentences. */
  because: string[]
}

export interface ForecastReport {
  plan_id: string
  forecasts: LiftForecast[]
  status: LiftStatus[]
  review: ForecastReview[] | null
}

/** Owner-only coaching caps (GET/PUT /admin/allowance). Amounts are LLM spend per month. */
export interface AllowanceSettings {
  trial_usd: number
  coach_usd: number
  /** Ceiling on everyone but the owner together, per month; 0 = no ceiling. */
  members_ceiling_usd: number
  /** Share of an allowance background jobs may use, (0..1]; they pause first. */
  background_share: number
  trial_days: number
}

export interface AdminAllowance extends AllowanceSettings {
  /** false: still the server's defaults. */
  stored: boolean
  /** "2026-11" */
  month: string
  members_spent_usd: number
}

export type MemberTier = 'trial' | 'coach' | 'included' | 'free'

/** A row of GET /admin/waitlist: someone waiting for an invite (not an account). */
export interface WaitlistEntry {
  email: string
  created_at: string
  /** An admin invited them; their first sign-in with this address gets in. */
  invited_at?: string | null
}

/** POST /admin/waitlist/invite. */
export interface WaitlistInviteResult {
  invited: number
  emailed: number
  /** Emails that didn't go out: those addresses stay uninvited. */
  failed: number
  /** Email is set up on the server at all. */
  mail: boolean
}

/** A row of GET /admin/members (the owner is not listed). */
export interface AdminMember {
  user_id: string
  email?: string | null
  display_name?: string | null
  tier: MemberTier
  /** An expired trial reads free. */
  effective_tier: MemberTier
  trial_ends_on: string | null
  month_spent_usd: number
  /** null: no cap. */
  allowance_usd: number | null
  created_at: string
  last_seen_at: string | null
  last_used_at?: string | null
  /** Paused by the owner: every request of theirs is refused. */
  blocked?: boolean
  /** Health holds on the member: "minor" stops coaching, "medical" / "pregnancy" pause the plan. */
  safety_flags?: string[]
  /** waiting: signed in, not let in yet (the join gate). */
  access?: 'active' | 'waiting'
  /** admin: also runs the server (Admin, set-up). Missing from servers before roles. */
  role?: 'member' | 'admin'
  is_you?: boolean // the admin looking (older servers leave it out)
  /** Every email the app sent them, newest first. Older servers leave it out. */
  emails?: SentEmail[]
  /** What went wrong for them (errors in their requests, their sync, their phone app),
   *  newest first, with the request id to search the logs with. Older servers leave it out. */
  problems?: MemberProblem[]
}

export interface MemberProblem {
  at: string
  what: string
  request_id: string | null
}

/** One email the app sent a member: what kind and when, never the words. */
export interface SentEmail {
  kind: string
  at: string
  /** false: the mail server refused it, so it never arrived. */
  sent: boolean
}

/** Who becomes a member on their first sign-in (owner only). */
export interface JoinSettings {
  mode: 'invite_only' | 'anyone'
  /** In "anyone" mode: at most this many new members a day; the rest wait. */
  daily_new_members: number
  /** In "anyone" mode: at most this many members in all (0 = no limit); the rest wait. */
  max_members?: number
  /** Gifts on sale (Give Alpeak). Left out: unchanged. */
  gifts?: boolean
}

/** The personal note at the end of the joining emails, per language, and its signature. */
export interface WelcomeNote {
  en: string
  fr: string
  /** Older servers leave it out. */
  de?: string
  it?: string
  by: string
}

/** A throwaway test account made in Admin: signs in with its fixed code, gets no email. */
export interface TestAccount {
  email: string
  /** Empty when the server can't read it any more. */
  code: string
  label: string
  created_at: string
  signed_in: boolean
}

export interface AdminJoin extends JoinSettings {
  waiting: number
  max_members: number
  /** Let in so far. Missing from older servers. */
  members?: number
  let_in_today?: number
  /** "You're in" and invitation emails go out (email set up on the server). */
  mail?: boolean
  gifts?: boolean
}

/** GET /me/plan: what the person's coaching includes and what they pay for (Settings →
 *  Membership). `payments` false: this server takes no payments (self-hosted). */
export interface Membership {
  payments: boolean
  tier: 'included' | 'owner' | 'trial' | 'coach' | 'free' | string
  trial_ends_on: string | null
  /** On Free after a trial: the day it ended. Older servers don't send it. */
  trial_ended_on?: string | null
  subscription: { state: 'active' | 'past_due' | 'paused' | 'cancelled' | string; current_period_end: string | null } | null
  pass_ends_on: string | null
  prices: Partial<Record<'monthly' | 'months_3' | 'months_6' | 'months_12', { amount_minor: number; currency: string }>>
  /** A subscription bought in the phone app (Apple or Google) that pays now. Older
   *  servers don't send it. */
  store_subscription?: { state: 'active' | 'past_due' | 'paused' | 'cancelled' | string; current_period_end: string | null; store: 'app_store' | 'play_store' | string } | null
  /** The id the phone app buys under; '' (or missing) while the app sells nothing. */
  store_user_id?: string
  /** Admins where a Stripe sandbox is set up: checkout can be a test payment. */
  test_payments?: boolean
  /** The New Year offer, while this person gets it: off the monthly price for `months`. */
  offer?: { amount_off_minor: number; months: number; join_by: string } | null
  /** What the website membership was bought with is a test payment, not real money. */
  test_purchase?: boolean
  /** The coach builds their next plan when this one ends. False on Free, and while their
   *  training is on hold. Older servers don't send it. */
  next_plan?: boolean
  /** Manage membership can open the payment provider's page for the website subscription. */
  can_manage?: boolean
  /** Free months from inviting friends that haven't started yet, and whether the next
   *  website payment is one of them. Older servers don't send them. */
  free_months?: number
  next_payment_free?: boolean
}

/** GET /me/invite (app/billing/invites.py). */
export interface Invite {
  link: string
  /** Free months for inviting, in the last year, of at most `limit`. */
  earned: number
  limit: number
  /** Someone a friend invited: training days left until both get their month. */
  days_left: number | null
}

/** GET /progress (app.coach.progress). Every number is what was lifted, never a target. */
export interface ProgressSet {
  date: string
  weight_kg: number | null
  reps: number | null
  /** How long it lasted, when no reps were counted (planks, cardio). */
  seconds?: number | null
}

export interface ProgressLift {
  exercise: string
  /** Done with a weight; otherwise the best set is the most reps, or the longest. */
  weighted: boolean
  sessions: number
  last_done: string
  best: ProgressSet
  first: ProgressSet
  latest: ProgressSet
  /** Each day's best set, oldest first (the latest days). */
  points: (ProgressSet & { e1rm_kg: number | null })[]
}

export interface Progress {
  as_of: string
  /** Workouts per Monday week, oldest first; the last is this week. */
  weeks: { start: string; workouts: number }[]
  lifts: ProgressLift[]
  /** Days that beat every earlier day on a lift, newest first (last 4 weeks). */
  records: ({ exercise: string } & ProgressSet)[]
  workouts: number
  /** Weeks in a row with a workout, up to this one (this week counts once trained in). */
  weeks_in_a_row?: number
  /** How far they've come since the start; null in the first weeks, or when nothing went up
   *  (app.coach.progress_moment). Missing from an older server. */
  moment?: ProgressMoment | null
  /** Its screen should open by itself now. */
  moment_due?: boolean
}

export type BodyArea = 'legs' | 'back' | 'chest' | 'shoulders' | 'arms' | 'core'

export interface ProgressMoment {
  /** The first workout's day. */
  since: string
  hours: number
  /** How much stronger, the most improved first. */
  areas: { area: BodyArea; percent: number }[]
}

/** POST /progress/moment: what the workouts ahead got; no plan when nothing changed. */
export interface MomentResult {
  plan: Plan | null
  changes: { more: boolean; since: string; areas: BodyArea[]; exercises: string[] }[]
}

/** GET /gifts/config (public): whether gifts are on sale, and what each costs. */
export interface GiftConfig {
  on_sale: boolean
  prices: { kind: 'months_3' | 'months_6' | 'months_12'; months: number; amount_minor: number | null; currency: string | null }[]
  /** The last day a gift can be sent (ISO). */
  latest_send_on: string | null
}

export interface GiftOrder {
  kind: 'months_3' | 'months_6' | 'months_12'
  to_email: string
  to_name?: string
  from_name?: string
  message?: string
  /** ISO day; left out: today. */
  send_on?: string
}

/** Admin: what to paste into Garmin's developer portal (GET /admin/garmin). */
export interface GarminSetup {
  configured: boolean
  callback_url: string
  push_url: string
  public_url_set: boolean
}

/** A new feature announced to the members already here (services/api/app/news.py). */
/** A new feature they have, in Settings > What's new. */
export interface WhatsNewItem extends NewsItem {
  /** What feedback about it is filed under. */
  feature: string
  /** Not released to everyone yet: they test it. */
  testing: boolean
}

export interface NewsItem {
  id: string
  title: string
  body: string
  action: string
  route: string
  /** A message left in the coach's box for them to send (route "/coach"). */
  starter: string
}

/** The mobility programme's routine (services/api/app/routers/routine.py). */
export type RoutineAfter = 'looser' | 'same' | 'worse'
export type RoutineLimit = 'no_floor' | 'seated' | 'bones' | 'bendy' | 'balance'
export interface RoutineItem {
  exercise_id: string
  name: string
  role: 'warm' | 'open' | 'strong' | 'practise'
  reps: number | null
  /** One round on one side. */
  seconds: number
  sides: boolean
  rounds: number
  own_time: boolean
  /** Where it's done; 'any': sitting or standing. */
  pos: 'stand' | 'sit' | 'any' | 'floor' | 'bed'
  note: string
  /** Getting into it and what to do. */
  how: string
  /** The gentle version, for where they feel it. */
  gentle: boolean
  /** Feels good to them. */
  liked: boolean
}
export interface RoutineToday {
  day: string
  /** Where they feel it; none: all over. */
  areas: string[]
  done: string[]
  finished: boolean
  minutes: number
  after: RoutineAfter | null
  seconds: number
  /** The question right after. */
  ask: string
  changed: string
  items: RoutineItem[]
}
export interface Routine {
  areas: { id: string; name: string }[]
  minutes: number
  limits: RoutineLimit[]
  /** The ones that fit this person. */
  asks: RoutineLimit[]
  /** None done yet. */
  first: boolean
  /** Exercises they asked not to see again. */
  hidden: number
  /** How many of the last ones they answered for left them looser. */
  looser: number
  answered: number
  today: RoutineToday
  /** Why training waits (a health flag); '' when it doesn't. */
  hold: string
  /** Their programme, in step with what they just did or said. */
  plan: Plan | null
}
export interface RoutineDone {
  day: string
  areas: string[]
  done: string[]
  minutes: number
  finished: boolean
  after?: RoutineAfter
  /** Made easier (-1) or harder (+1), for next time too. */
  changed: Record<string, number>
  liked: Record<string, boolean>
  hidden: string[]
}

/** The workout in progress on this phone, as the coach is told of it with a message
 *  (POST /chat `live`): nothing of it is on the server until it's saved. */
export interface LiveNow {
  session_id: string
  exercises: {
    prescription_id: string
    /** Done in place of the planned one, or `added` on top. */
    exercise_id?: string
    added?: boolean
    sets: number
    done: number
    skipped: number
    rep_low?: number | null
    rep_high?: number | null
    work_seconds?: number | null
    rest_seconds?: number | null
    per_side?: boolean
  }[]
}
