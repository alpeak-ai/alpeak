"""Per-user monthly LLM budget cap (DESIGN.md §2.10, §8; .vibe/skills/llm-eval + dev-workflow).

`LLM_MONTHLY_BUDGET_USD` is a hard cap on chat spend for the calendar month (UTC).
0 (the default) means no cap. At the cap, POST /chat returns a budget-reached
response and the UI shows chat paused; every non-chat feature keeps working.

Spend is derived from the metered `UsageEvent` rows (the gateway records one per real
provider call) — there is no separate ledger to keep in sync.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from app.config import Settings
from app.data.repository import Repository
from app.models.common import SINGLE_USER_ID


def month_key(now: datetime | None = None) -> str:
    """UTC calendar month ("2026-11") a usage event counts toward."""
    now = now or datetime.now(UTC)
    return now.astimezone(UTC).strftime("%Y-%m")


def spent_month_usd(repo: Repository, user_id: str, now: datetime | None = None) -> float:
    key = month_key(now)
    total = 0.0
    for e in repo.list_usage(user_id):
        created = e.created_at
        if created is None:
            continue
        if created.astimezone(UTC).strftime("%Y-%m") == key:
            total += e.cost_usd
    return round(total, 6)


@dataclass
class BudgetStatus:
    monthly_budget_usd: float  # 0 = no cap
    month: str  # "2026-11" (UTC)
    spent_usd: float
    remaining_usd: float
    reached: bool  # True only when a cap is set AND spent >= cap

    @property
    def cap_enabled(self) -> bool:
        return self.monthly_budget_usd > 0


def budget_status(
    repo: Repository, user_id: str = SINGLE_USER_ID, settings: Settings | None = None,
    now: datetime | None = None,
) -> BudgetStatus:
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    cap = settings.llm_monthly_budget_usd
    spent = spent_month_usd(repo, user_id, now)
    reached = cap > 0 and spent >= cap
    return BudgetStatus(
        monthly_budget_usd=cap,
        month=month_key(now),
        spent_usd=spent,
        remaining_usd=round(max(0.0, cap - spent), 6) if cap > 0 else 0.0,
        reached=reached,
    )
