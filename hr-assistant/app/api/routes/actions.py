"""The panel's cards: list the open ones, show one to its owner (the MCP confirm page in Horilla),
and answer one. Who answers is the verified login; the body names only the card, its hash and
the answer."""

import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from app.actions.service import Busy
from app.clients.horilla import NotAllowed, NotFound, NotSignedIn, Unavailable
from app.core.identity import CurrentUserDep

router = APIRouter(prefix="/v1/actions", tags=["actions"])


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card_id: uuid.UUID
    hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    answer: Literal["yes", "no", "approve", "reject"]


class ActionResponse(BaseModel):
    reply: str
    outcome: str
    card: dict | None = None


class Cards(BaseModel):
    cards: list[dict]


def _actions(request: Request):
    return request.app.state.actions, getattr(request.app.state, "provider", None)


@router.get("/cards")
async def cards(user: CurrentUserDep, request: Request) -> Cards:
    actions, provider = _actions(request)
    try:
        found = await actions.cards(
            request.app.state.horilla, user, provider, request.app.state.clock()
        )
    except (SQLAlchemyError, OSError, Busy, Unavailable):
        found = []  # the panel works without cards; nothing is lost, they come back next time
    except NotSignedIn as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from None
    return Cards(cards=found)


@router.get("/{thread_id}")
async def one(thread_id: uuid.UUID, user: CurrentUserDep, request: Request) -> dict:
    actions, _ = _actions(request)
    try:
        return await actions.card_for(user, thread_id, request.app.state.clock())
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such card.") from None
    except NotAllowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "That card is not yours.") from None


@router.post("/{thread_id}")
async def answer(
    thread_id: uuid.UUID, body: Answer, user: CurrentUserDep, request: Request
) -> ActionResponse:
    actions, provider = _actions(request)
    try:
        reply = await actions.press(
            request.app.state.horilla,
            user,
            provider,
            thread_id,
            body.card_id,
            body.hash,
            body.answer,
            request.app.state.clock(),
        )
    except NotSignedIn as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from None
    except Unavailable as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from None
    except Busy:
        return ActionResponse(reply="That card is being sent right now.", outcome="busy")
    return ActionResponse(reply=reply.reply, outcome=reply.outcome, card=reply.card)
