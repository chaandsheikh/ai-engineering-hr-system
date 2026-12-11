import logging

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.horilla import NotSignedIn, Unavailable
from app.core.identity import CurrentUser, CurrentUserDep
from app.db.repository import save_exchange
from app.db.session import SessionDep
from app.schemas.chat import ChatRequest, ChatResponse
from app.services import memory
from app.services.assistant import answer

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1", tags=["chat"])


async def answer_and_save(
    request: Request, user: CurrentUser, session: AsyncSession, question: str, channel: str
) -> ChatResponse:
    """The one path for a question, typed or spoken: recall the chat, answer, save the exchange,
    and bring the notes up to date without keeping the answer waiting."""
    settings = request.app.state.settings
    maker = request.app.state.sessionmaker
    provider = getattr(request.app.state, "provider", None)
    quiet = settings.chat_quiet_minutes
    remembered = await memory.recall(maker, user.employee_id, quiet)
    try:
        result = await answer(
            request.app.state.horilla,
            user,
            question,
            provider,
            settings.claude_max_rounds,
            settings.claude_deadline_seconds,
            getattr(request.app.state, "policies", None),
            remembered,
            settings.context_token_budget,
        )
    except NotSignedIn as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from None
    except Unavailable as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from None

    reply, intent = result.reply, result.intent
    conversation_id, saved = None, False
    try:
        belongs = {"epoch": remembered.epoch, "quiet_minutes": quiet} if remembered else {}
        conversation_id = await save_exchange(
            session, user.employee_id, question, reply, intent, **belongs
        )
        saved = True
        if remembered:
            memory.note_later(maker, provider, user.employee_id, remembered.epoch)
    except (SQLAlchemyError, OSError) as exc:
        # Storage is optional for answering; the user still gets the reply.
        logger.warning(
            "history not saved employee=%s error=%s", user.employee_id, type(exc).__name__
        )
    logger.info(
        "chat channel=%s employee=%s role=%s route=%s intent=%s tools=%s sources=%d saved=%s",
        channel,
        user.employee_id,
        user.role,
        result.route,
        intent,
        ",".join(result.tools_used) or "-",
        len(result.sources),
        saved,
    )
    return ChatResponse(
        reply=reply,
        intent=intent,
        conversation_id=conversation_id,
        history_saved=saved,
        route=result.route,
        tools_used=result.tools_used,
        sources=result.sources,
    )


@router.post("/chat")
async def chat(
    body: ChatRequest, user: CurrentUserDep, session: SessionDep, request: Request
) -> ChatResponse:
    return await answer_and_save(request, user, session, body.message.strip(), "text")
