# Coaching allowance (cost control)

Every model call is metered to the person it ran for (`UsageEvent.user_id`). The
allowance turns that meter into a monthly limit for everyone not on Included
(`services/api/app/coach/allowance.py`). Admins are roles, not tiers (`app/roles.py`).

## Tiers

| Tier | Who | Coach (chat, adjustments, learning) |
| --- | --- | --- |
| included | the first admin, and anyone an admin puts on it (a self-hosted server's one user too) | unlimited (`LLM_MONTHLY_BUDGET_USD` still applies) |
| trial | every new account, for `trial_days`, or until 4 days after their first programme's last workout if that is later (at most 60 days) | yes, up to the trial allowance |
| coach | a paid membership, or set by an admin | yes, up to the Coach allowance |
| free | a trial that ended | no model calls: plan, logging and sync only |

## How the limit works

- **Monthly allowance** per tier, in USD of model spend, per UTC calendar month.
- **Background first:** profile learning, knowledge synthesis and summaries stop at
  `background_share` (80%) of it, so what is left goes to the person's own chat.
- **At 100%** every model call for that person is refused. Chat shows plain words
  ("You've used this month's coaching. Your coach is back on 1 December."). Plan,
  logging and sync keep working.
- **Ceiling:** all members together stop at `members_ceiling_usd` a month, however the
  spend is spread. Spend on Included doesn't count toward it.
- Starting over doesn't reset the month's spend.
- Members never see dollars: Settings shows "Coaching this month" as a share.

The gateway checks before every call (`spend_guard`), so a new feature is covered
without extra code; it raises `AllowanceReachedError`, a kind of `LLMNotConfiguredError`.

## Abuse guards

- **Holds, not just checks.** Before each call the gateway works out the most it can cost
  (its prompt plus a full `max_tokens` reply at the model's list price) and
  `allowance.reserve()` holds that amount, under one lock, against the user's allowance and
  the members ceiling. Calls in flight count as spent, so parallel requests can't all pass
  on the same balance, and a call that wouldn't fit in what's left is refused before it
  starts. The hold is released once the call is metered.
- **Trials' share.** Trial accounts together stop at `TRIAL_CEILING_SHARE` (default 0.5)
  of the ceiling, so throwaway trials can't pause the coach for members on Coach.
- **One turn at a time, and a window** (`app/coach/turn_limits.py`): a second chat
  message while one is being answered is a 409 `busy`; a member gets
  `LLM_RATE_LIMIT_TURNS` model turns per `LLM_RATE_LIMIT_WINDOW_SECONDS` (429
  `slow_down`, with `Retry-After`). Included is exempt from the window.
- **Per turn.** A chat turn stops calling the model once it has cost `CHAT_TURN_MAX_USD`.
- **Input size.** A message (chat, message-driven adapt) is at most 4,000 characters; each
  older turn fed to the model is clipped to 8,000; a tap label is stored at 80.
- **Prices.** A model with no price in `app/llm/pricing.py` is an error (the app refuses to
  start with one routed), never metered as free.
- **No dollars to members.** `/usage`, `/chat/status` budget numbers and a chat reply's
  usage and tool trace are for admins only.

## Changing the numbers

The env vars (`ALLOWANCE_TRIAL_USD`, `ALLOWANCE_COACH_USD`, `ALLOWANCE_BACKGROUND_SHARE`,
`TRIAL_DAYS`, `MEMBERS_MONTHLY_CEILING_USD`) are only the defaults. An admin changes
them at runtime, no redeploy:

- `GET /admin/allowance`, `PUT /admin/allowance` (all five numbers)
- `GET /admin/members`: tier, this month's spend, last seen, email and name
- `PUT /admin/members/{user_id}` `{"tier": "coach"}` (or `free`, or `trial` with
  `trial_days`)

All `/admin/*` routes are for admins only.

## Backstop

Also set a monthly spend limit on the AI service's account itself (console, Limits), a bit
above the ceiling plus your own use, in case of a bug here.
