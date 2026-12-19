"""Debug endpoints for development and troubleshooting."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth import require_admin
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.admin)])


@router.post("/debug/wipe", status_code=200)
def wipe_user_data(user_id: str = Depends(require_admin)) -> dict[str, str]:
    """Wipe all user data from the database. DEBUG ONLY.
    
    This endpoint removes all plans, messages, usage events, readiness entries,
    observations, sync cursors, and learnings for the authenticated user.
    """
    c = get_container()
    c.repo.wipe_user_data(user_id)
    # Synthesized knowledge is derived from this user's data: drop it too.
    c.curation.forget_athlete(user_id)
    c.knowledge.reindex()
    # Announcements sent from Admin (app.news): a wiped server announces nothing, so a
    # browser test that sent one never leaves it popping up in the next test.
    from app.models import NewsState

    c.repo.save_news_state(NewsState())
    return {"status": "ok", "message": f"Wiped all data for user {user_id}"}


@router.get("/debug/conversations")
def get_conversations(user_id: str = Depends(require_admin)) -> dict:
    """Get all conversations for the user as JSON. DEBUG ONLY."""
    c = get_container()
    
    from app.data.repository import InMemoryRepository
    if isinstance(c.repo, InMemoryRepository):
        conversations = {}
        for conv_id, messages in c.repo._messages.items():
            conversations[conv_id] = [
                {
                    "id": msg.id,
                    "role": msg.role.value,
                    "content": msg.content,
                    "created_at": msg.created_at.isoformat() if msg.created_at else None,
                }
                for msg in messages
            ]
        return {"conversations": conversations}
    else:
        raise HTTPException(
            status_code=501,
            detail="Conversation export not implemented for this database backend",
        )


class _FeatureIn(BaseModel):
    mode: Literal["on", "off", "admins"] | None = None


@router.put("/debug/features/{feature_id}")
def set_feature(feature_id: str, body: _FeatureIn,
                _: str = Depends(require_admin)) -> dict[str, str]:
    """A feature switch for everyone, as the hosted Admin screen sets it. DEBUG ONLY:
    browser tests switch features on and off (a self-hosted server uses FEATURE_<ID>)."""
    from app import features

    if features.get(feature_id) is None:
        raise HTTPException(status_code=404, detail="no such feature")
    features.set_everyone(get_container().repo, feature_id, body.mode)
    return {"id": feature_id, "mode": body.mode or "default"}


@router.post("/debug/news/{news_id}")
def send_news(news_id: str, _: str = Depends(require_admin)) -> dict[str, str]:
    """Send an announcement in the app, as the hosted Admin screen does. DEBUG ONLY:
    browser tests check what members see."""
    from app import news

    a = news.get(news_id)
    if a is None:
        raise HTTPException(status_code=404, detail="no such announcement")
    try:
        news.send(get_container().repo, a, push=False, settings=get_container().settings)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="already sent") from exc
    return {"id": news_id}
