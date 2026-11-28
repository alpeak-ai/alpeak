"""Debug endpoints for development and troubleshooting."""

from fastapi import APIRouter, Depends, HTTPException

from app.auth import require_admin
from app.container import get_container

router = APIRouter()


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
