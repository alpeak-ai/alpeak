"""Knowledge curation surface (DESIGN.md §8 Knowledge, §9 long loop).

The periodic synthesis (scheduler, weekly) stages insights in the curation gate; these
endpoints are the manual review half: list the queue, approve / reject / request changes,
and promote a reviewed synthesized pack so the coach can cite it in chat.

- `GET  /knowledge/curation`            — queue, stats, synthesized packs, last run
- `POST /knowledge/curation/review`     — review one item (approve applies it to a
                                           `synthesized-*` pack, still pending_review)
- `POST /knowledge/packs/{id}/promote`  — pending_review synthesized pack → approved;
                                           chat re-indexes and can cite it
- `POST /knowledge/synthesis/run`       — manual trigger (skips the cadence check only;
                                           needs an LLM key, respects the budget cap)
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth import require_admin
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free
from app.knowledge.periodic import last_synthesis_run, run_periodic_synthesis
from app.models.knowledge import CurationItem, KnowledgePack, ReviewAction

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.admin)])


class SynthesizedPackOut(BaseModel):
    id: str
    name: str
    status: str
    entries: int


class CurationOut(BaseModel):
    pending: list[CurationItem]
    stats: dict
    synthesized_packs: list[SynthesizedPackOut]
    last_synthesis: datetime | None = None


class ReviewIn(BaseModel):
    item_id: str
    action: ReviewAction
    notes: str | None = None


class SynthesisRunOut(BaseModel):
    ran: bool
    reason: str
    observations: int = 0
    insights: int = 0
    queued: int = 0
    auto_approved: int = 0
    cost_usd: float = 0.0


@router.get("/knowledge/curation", response_model=CurationOut)
def curation(user_id: str = Depends(require_admin)) -> CurationOut:
    c = get_container()
    return CurationOut(
        pending=c.curation.list_pending(),
        stats=c.curation.get_stats(),
        synthesized_packs=[
            SynthesizedPackOut(
                id=p.id, name=p.name, status=p.status.value, entries=len(p.entries)
            )
            for p in c.curation.synthesized_packs()
        ],
        last_synthesis=last_synthesis_run(c.repo, user_id),
    )


@router.post("/knowledge/curation/review", response_model=CurationItem)
def review(req: ReviewIn, user_id: str = Depends(require_admin)) -> CurationItem:
    c = get_container()
    item = c.curation.review(req.item_id, req.action, reviewer=user_id, notes=req.notes)
    if item is None:
        raise HTTPException(status_code=404, detail="curation item not found or not pending")
    return item


@router.post("/knowledge/packs/{pack_id}/promote", response_model=KnowledgePack)
def promote(pack_id: str, user_id: str = Depends(require_admin)) -> KnowledgePack:
    c = get_container()
    try:
        pack = c.curation.promote_pack(pack_id, reviewer=user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="no synthesized pack with that id") from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    c.knowledge.reindex()  # promoted entries are now retrievable + citable in chat
    return pack


@router.post("/knowledge/synthesis/run", response_model=SynthesisRunOut)
def run_synthesis(user_id: str = Depends(require_admin)) -> SynthesisRunOut:
    c = get_container()
    if c.settings.llm_offline:
        raise HTTPException(status_code=503, detail={"reason": "no_llm_key"})
    report = run_periodic_synthesis(
        repo=c.repo, synthesizer=c.synthesizer, gate=c.curation, user_id=user_id,
        settings=c.settings, force=True,
    )
    if report.reason == "budget_reached":
        raise HTTPException(status_code=429, detail={"reason": "budget_reached"})
    return SynthesisRunOut(**report.__dict__)
