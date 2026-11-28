from fastapi import APIRouter, Depends

from app.auth import get_user_id
from app.coach import budget
from app.coach.schemas import UsageSummaryOut
from app.container import get_container
from app.tenancy import is_owner

router = APIRouter()


@router.get("/usage", response_model=UsageSummaryOut)
def usage(user_id: str = Depends(get_user_id)) -> UsageSummaryOut:
    """Per-feature, per-model LLM spend (DESIGN.md §2.10/§8). Only real provider calls
    are metered — keyless there is no chat at all (503), so nothing is recorded.

    The owner's view: a member gets an empty summary (they read their allowance in plain
    words, never dollars; security review 2026-11-27)."""
    c = get_container()
    if not is_owner(user_id):
        return UsageSummaryOut(month=budget.month_key())
    events = c.repo.list_usage(user_id)
    out = UsageSummaryOut()
    for e in events:
        out.total_usd += e.cost_usd
        out.event_count += 1
        out.tokens_in += e.tokens_in
        out.tokens_out += e.tokens_out
        out.by_feature[e.feature.value] = round(
            out.by_feature.get(e.feature.value, 0.0) + e.cost_usd, 6
        )
        out.by_model[e.model] = round(out.by_model.get(e.model, 0.0) + e.cost_usd, 6)
    out.total_usd = round(out.total_usd, 6)
    b = budget.budget_status(c.repo, user_id, c.settings)
    out.month = b.month
    out.month_usd = b.spent_usd
    return out
