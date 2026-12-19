"""The programming rule book, read-only (DESIGN.md §10).

- `GET /rulebook`              — version, every rule, claim and source
- `GET /rulebook/rules/{id}`   — one rule with its claims and their sources: what a
                                 "Why?" menu on a decision-trace entry opens

The plan's decision trace (`why` on blocks, sessions and prescriptions) names rules by id;
this is where the evidence behind them lives.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app import rulebook
from app.auth import get_user_id
from app.entitlements import Entitlement as E
from app.entitlements import free

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.your_plan)])


@router.get("/rulebook")
def get_rulebook(user_id: str = Depends(get_user_id)) -> dict:
    book = rulebook.get()
    return {
        "version": book.version,
        "rules": [r.model_dump() for r in book.rules],
        "claims": [c.model_dump() for c in book.claims],
        "sources": [s.model_dump() | {"citation": s.citation} for s in book.sources],
    }


@router.get("/rulebook/rules/{rule_id}")
def get_rule(rule_id: str, user_id: str = Depends(get_user_id)) -> dict:
    try:
        return rulebook.get().evidence(rule_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"no rule {rule_id!r}") from None
