import logging

from fastapi import APIRouter, HTTPException, status
from sqlalchemy.exc import SQLAlchemyError

from app.core.identity import CurrentUserDep
from app.db.repository import delete_conversations, forget_chat, recent_messages
from app.db.session import SessionDep
from app.schemas.chat import HistoryMessage, HistoryResponse

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/conversations", tags=["conversations"])


@router.get("/current")
async def current_conversation(user: CurrentUserDep, session: SessionDep) -> HistoryResponse:
    """The caller's own latest conversation. There is no id parameter to tamper with."""
    try:
        conversation_id, messages = await recent_messages(session, user.employee_id)
    except (SQLAlchemyError, OSError) as exc:
        logger.warning(
            "history unavailable employee=%s error=%s", user.employee_id, type(exc).__name__
        )
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "History is not available right now."
        ) from None
    return HistoryResponse(
        conversation_id=conversation_id,
        messages=[
            HistoryMessage(role=m.role, content=m.content, created_at=m.created_at)
            for m in messages
        ],
    )


@router.delete("/current")
async def clear_chat(user: CurrentUserDep, session: SessionDep) -> dict[str, bool]:
    """Delete the caller's own chat history. Nobody else's can be named."""
    try:
        await delete_conversations(session, user.employee_id)
    except (SQLAlchemyError, OSError) as exc:
        logger.warning("clear failed employee=%s error=%s", user.employee_id, type(exc).__name__)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "The chat could not be cleared."
        ) from None
    return {"cleared": True}


@router.post("/forget")
async def forget(user: CurrentUserDep, session: SessionDep) -> dict[str, bool]:
    """Logout: forget the caller's own chat. The saved messages stay in their history."""
    try:
        await forget_chat(session, user.employee_id)
    except (SQLAlchemyError, OSError) as exc:
        logger.warning("forget failed employee=%s error=%s", user.employee_id, type(exc).__name__)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "The chat could not be forgotten."
        ) from None
    return {"forgotten": True}
