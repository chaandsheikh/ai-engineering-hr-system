import logging

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.actions import rules as action_rules
from app.actions.service import Busy, Reply
from app.clients.horilla import NotSignedIn, Unavailable
from app.core.identity import CurrentUser, CurrentUserDep
from app.db.repository import save_exchange
from app.db.session import SessionDep
from app.schemas.chat import ChatRequest, ChatResponse
from app.services import memory
from app.services import reply_service as replies
from app.services.assistant import Answer, answer
from app.services.intent_service import detect_intent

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
    card = None
    try:
        acted = await act(request, user, provider, question)
        if acted is not None:
            result = Answer(acted.reply, f"action_{acted.outcome}", "action")
            card = acted.card
        else:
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
                agent_sdk=_agent_sdk(settings, user, provider),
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
        card=card,
    )


async def act(request: Request, user: CurrentUser, provider, question: str) -> Reply | None:
    """Phase 6: a request to act, or a short answer to an open card. None: a question, which
    keeps its Phase 1-5 path. Without Claude, actions are simply not offered."""
    if provider is None:
        if action_rules.wants_action(question):
            return Reply(replies.READ_ONLY, "not_offered")
        return None
    actions = getattr(request.app.state, "actions", None)
    if actions is None:
        return None
    try:
        return await actions.chat(
            request.app.state.horilla, user, provider, question, request.app.state.clock()
        )
    except Busy:
        return Reply("That card is being sent right now.", "busy")
    except (SQLAlchemyError, OSError) as exc:
        logger.warning(
            "actions unavailable employee=%s error=%s", user.employee_id, type(exc).__name__
        )
        if action_rules.wants_action(question):
            return Reply(
                "Leave requests can't be made from here right now. "
                "Please use the Leave page in Horilla.",
                "unavailable",
            )
        return None


@router.post("/chat")
async def chat(
    body: ChatRequest, user: CurrentUserDep, session: SessionDep, request: Request
) -> ChatResponse:
    return await answer_and_save(request, user, session, body.message.strip(), "text")


def _agent_sdk(settings, user, provider):
    """The Phase 7 trial, only when it is switched on, a key is set and the package is there."""
    if not settings.agent_sdk_enabled or provider is None:
        return None
    from app.agent_sdk import adapter

    if not adapter.available():
        logger.warning("AGENT_SDK_ENABLED is on but claude-agent-sdk is not installed")
        return None

    async def run(message: str) -> Answer:
        done = await adapter.answer(settings, user.token, message)
        route = "agent_sdk" if done.ok else f"agent_sdk_{done.stopped}"
        return Answer(done.reply, detect_intent(message), route, done.tools_called)

    return run
