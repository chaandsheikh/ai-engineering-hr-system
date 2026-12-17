"""The doors into the action graph: a chat message (typed or spoken), a press on a card, and the
list of open cards. A yes is accepted here only if it wins one UPDATE in the database: this
card, these details, still open, not expired, by the person the card belongs to."""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime

import httpx
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command

from app.actions import graph as g
from app.actions import horilla_leave as hl
from app.actions import rules, store
from app.actions.checkpoints import make_pool
from app.clients.horilla import NotAllowed, NotFound
from app.core.config import Settings
from app.core.identity import CurrentUser
from app.db.models import ActionRequest

logger = logging.getLogger(__name__)

ANSWERS = {"request": ("yes", "no"), "cancel": ("yes", "no"), "decide": ("approve", "reject", "no")}
MAX_TEAM_CARDS = 10


@dataclass
class Reply:
    reply: str
    outcome: str  # card, question, refused, sent, declined, expired, unknown, busy
    card: dict | None = None


class Busy(Exception):
    pass


class Actions:
    def __init__(self, settings: Settings, maker: store.Maker):
        self.settings, self.maker = settings, maker
        self.pool = None
        self.graph = None
        self.opening = asyncio.Lock()

    async def ready(self):
        # One pool per process, even when the first calls come together (review, 7.2): a second
        # pool would hold connections the role's limit of 10 has no room for.
        async with self.opening:
            if self.graph is None:
                pool = make_pool(self.settings)
                await pool.open(wait=True, timeout=5)
                self.pool, self.graph = pool, g.build(AsyncPostgresSaver(pool))
        return self.graph

    async def close(self) -> None:
        if self.pool is not None:
            await self.pool.close()

    # ---- chat: a message that asks to act, or a short answer to an open card -----------------

    async def chat(
        self, http, user: CurrentUser, provider, message: str, now: datetime
    ) -> Reply | None:
        word = rules.answer_word(message)
        if word:
            typed = await self.typed(http, user, provider, word, now)
            if typed is not None:
                return typed
        kind = rules.wants_action(message)
        if kind is None:
            return None
        return await self.start(http, user, provider, message, kind, now)

    async def propose(self, http, user: CurrentUser, args: dict, now: datetime) -> Reply:
        """request_leave over MCP: the details came structured, so Claude is not asked; the same
        checks and the same card follow. The same details again return the card already open."""
        for row in await store.rows(self.maker, user.employee_id, ("request",), ("open",)):
            if row.card is None and row.lease_until and row.lease_until > now:
                raise Busy()  # a card still being made (a call the time limit gave up on)
            if row.card and row.card_expires_at > now and _same(row.args, args):
                await store.audit(
                    self.maker,
                    row,
                    "repeated",
                    card_id=row.card_id,
                    args_hash=row.args_hash,
                    detail="mcp",
                )
                return Reply(card_text(row.card), "card", row.card)
        return await self.start(http, user, None, "", "request", now, args=args)

    async def start(self, http, user, provider, message, kind, now, args=None) -> Reply:
        for old in await store.rows(self.maker, user.employee_id, ("request", "cancel"), ("open",)):
            await self._finish(http, user, old, "superseded", now)
        row = ActionRequest(kind=kind, actor_employee_id=user.employee_id, status="open")
        await store.add(self.maker, row)
        state = {
            "thread_id": str(row.thread_id),
            "kind": kind,
            "actor": user.employee_id,
            "actor_name": user.name,
        }
        if args:
            state["args"] = args
        ctx = self._ctx(http, user, now, provider, message)
        reply = await self._run(row.thread_id, state, ctx, now)
        if reply.outcome in ("question", "refused"):
            await store.change(self.maker, row.thread_id, when=("open",), status="failed")
        return reply

    async def typed(self, http, user, provider, word: str, now) -> Reply | None:
        """A typed or spoken answer counts only while a card is open, and only if it is clear
        which card it answers."""
        own = [
            r
            for r in await store.rows(
                self.maker, user.employee_id, ("request", "cancel"), ("open",)
            )
            if r.card
        ]
        team = [
            r
            for r in await store.rows(self.maker, user.employee_id, ("decide",), ("open",))
            if r.card
        ]
        if not own and not team:
            return None
        if word == "yes":
            fits = own
        elif word == "no":
            fits = own + team
        else:
            fits = team
        if not fits:
            if word == "yes":
                return Reply("Approve or reject? Please use the buttons on the card.", "question")
            return Reply("Please use the buttons on your card.", "question")
        if len(fits) > 1:
            return Reply(
                f"Which one? You have {len(fits)} cards open: please use the buttons "
                "on the card you mean.",
                "question",
            )
        row = fits[0]
        return await self.press(
            http, user, provider, row.thread_id, row.card_id, row.args_hash, word, now
        )

    # ---- a press on a card --------------------------------------------------------------------

    async def press(
        self,
        http,
        user,
        provider,
        thread_id: uuid.UUID,
        card_id: uuid.UUID,
        digest: str,
        answer: str,
        now: datetime,
    ) -> Reply:
        if provider is None:
            return Reply(NOT_OFFERED, "refused")
        row = await store.get(self.maker, thread_id)
        if row is None:
            return Reply("I can't find that card. Nothing was sent.", "refused")
        if row.actor_employee_id != user.employee_id:
            await store.audit(
                self.maker,
                row,
                "refused_not_yours",
                actor=user.employee_id,
                answer=answer,
                card_id=card_id,
            )
            return Reply("That card is not yours. Nothing was sent.", "refused")
        if not await store.lease(self.maker, thread_id, now, self.settings.action_lease_seconds):
            return Reply("That card is being sent right now. Nothing more was sent.", "busy")
        try:
            return await self._press(http, user, provider, thread_id, card_id, digest, answer, now)
        finally:
            await store.give_back(self.maker, thread_id)

    async def _press(self, http, user, provider, thread_id, card_id, digest, answer, now) -> Reply:
        row = await store.get(self.maker, thread_id)  # read again, now that we hold the lease
        ctx = self._ctx(http, user, now, provider)
        same = str(card_id) == str(row.card_id) and digest == row.args_hash
        if answer not in ANSWERS[row.kind]:
            await store.audit(self.maker, row, "refused_answer", answer=answer, card_id=card_id)
            return await self._refused(
                user, "That answer does not fit this card. Nothing was sent."
            )
        if row.status == "open" and row.card_id is not None:
            if not same:
                await store.audit(
                    self.maker,
                    row,
                    "refused_changed",
                    answer=answer,
                    card_id=card_id,
                    args_hash=digest[:64],
                )
                return Reply(
                    "That yes was for other details, so nothing was sent. Please check this card.",
                    "refused",
                    row.card,
                )
            if row.card_expires_at <= now:
                await store.audit(
                    self.maker,
                    row,
                    "refused_expired",
                    answer=answer,
                    card_id=card_id,
                    args_hash=digest,
                )
                if row.kind == "decide":
                    ctx.target = await self._target(http, user, row)
                    if ctx.target is None:
                        return await self._resume(row, {"answer": "gone"}, ctx, now)
                again = await self._resume(row, {"answer": "expired"}, ctx, now)
                if again.card:
                    return Reply(
                        "That card had expired, so nothing was sent. Here is a new one: "
                        "please check it again.",
                        "expired",
                        again.card,
                    )
                return again
            if answer == "no":
                return await self._resume(row, {"answer": "no"}, ctx, now)
            if not await store.claim(self.maker, thread_id, card_id, digest, now):
                await store.audit(self.maker, row, "refused_used", answer=answer, card_id=card_id)
                return await self._refused(user, "That card was already used.")
            resume = {
                "answer": answer,
                "card_id": str(card_id),
                "hash": digest,
                "by": user.employee_id,
            }
            return await self._resume(row, resume, ctx, now)
        if row.status in ("confirmed", "sending") and same and answer != "no":
            # An earlier try did not finish (Horilla's answer was lost, or the process stopped):
            # run the step again. It looks for its own request key before it writes.
            return await self._run(thread_id, None, ctx, now, leased=True)
        await store.audit(self.maker, row, "refused_used", answer=answer, card_id=card_id)
        return await self._refused(user, "That card was already used, so nothing more was sent.")

    async def card_for(self, user: CurrentUser, thread_id: uuid.UUID, now: datetime) -> dict:
        """One card, for the MCP confirm page: its owner only. Anyone else is refused and that is
        audited. `open` is whether a Confirm on it could still count; `retry`, whether a Confirm
        was given but Horilla's answer was lost, so a Confirm again checks (never sends twice)."""
        row = await store.get(self.maker, thread_id)
        if row is None or row.card is None:
            raise NotFound("no such card")
        if row.actor_employee_id != user.employee_id:
            await store.audit(
                self.maker, row, "refused_not_yours", actor=user.employee_id, answer="view"
            )
            raise NotAllowed("not your card")
        live = row.status == "open" and row.card_expires_at > now
        retry = row.status in ("confirmed", "sending")
        return {"card": row.card, "status": row.status, "open": live, "retry": retry}

    # ---- the cards a person has open ----------------------------------------------------------

    async def cards(self, http, user: CurrentUser, provider, now: datetime) -> list[dict]:
        if provider is None:
            return []
        await self._settle(http, user, now)
        own = [
            r.card
            for r in await store.rows(
                self.maker, user.employee_id, ("request", "cancel"), ("open",)
            )
            if r.card
        ]
        try:
            team = await hl.team_waiting(http, user.token)
        except (NotAllowed, NotFound):
            team = []  # not a manager: Horilla lists nobody
        live = {
            r.horilla_request_id: r
            for r in await store.rows(self.maker, user.employee_id, ("decide",), store.LIVE)
        }
        shown = []
        for target in team[:MAX_TEAM_CARDS]:
            if target.employee_id in (None, user.employee_id):
                continue  # never a card for one's own request
            row = live.pop(target.id, None)
            if row and row.status == "open" and row.args == target.details():
                shown.append(row.card)
                continue
            if row and row.status == "open":
                await self._finish(http, user, row, "gone", now)
            elif row:
                continue  # being sent right now
            card = await self._start_decide(http, user, target, now)
            if card:
                shown.append(card)
        for row in live.values():  # no longer waiting in Horilla
            if row.status == "open":
                await self._finish(http, user, row, "gone", now)
        return own + shown

    async def _start_decide(self, http, user, target: hl.LeaveRequest, now) -> dict | None:
        row = ActionRequest(
            kind="decide",
            actor_employee_id=user.employee_id,
            horilla_request_id=target.id,
            status="open",
        )
        if await store.add(self.maker, row) is None:
            return None  # opened in another tab at the same moment
        state = {
            "thread_id": str(row.thread_id),
            "kind": "decide",
            "actor": user.employee_id,
            "actor_name": user.name,
        }
        ctx = self._ctx(http, user, now)
        ctx.target = target
        reply = await self._run(row.thread_id, state, ctx, now)
        return reply.card

    async def _settle(self, http, user, now) -> None:
        """Requests decided in Horilla's own pages: bring their threads to the end."""
        waiting = await store.rows(self.maker, user.employee_id, ("request",), ("waiting",))
        if not waiting:
            return
        mine = {r.id: r.status for r in await hl.my_requests(http, user.token)}
        for row in waiting:
            status = mine.get(row.horilla_request_id, "withdrawn")
            if status != "requested":
                await self._tell_waiting(
                    http,
                    user,
                    row.horilla_request_id,
                    {"cancelled": "withdrawn"}.get(status, status),
                    now,
                )

    async def _tell_waiting(self, http, user, request_id: int, status: str, now) -> None:
        for row in await store.waiting_for(self.maker, request_id):
            try:
                await self._run(
                    row.thread_id,
                    Command(resume={"status": status}),
                    self._ctx(http, user, now),
                    now,
                )
            except Busy:
                logger.info("action thread busy thread=%s", row.thread_id)

    async def _finish(self, http, user, row: ActionRequest, why: str, now) -> None:
        try:
            await self._run(
                row.thread_id, Command(resume={"answer": why}), self._ctx(http, user, now), now
            )
        except Busy:
            pass

    async def _target(self, http, user, row) -> hl.LeaveRequest | None:
        try:
            team = await hl.team_waiting(http, user.token)
        except (NotAllowed, NotFound):
            return None
        return next((t for t in team if t.id == row.horilla_request_id), None)

    # ---- running the graph --------------------------------------------------------------------

    async def _resume(self, row, value: dict, ctx, now) -> Reply:
        return await self._run(row.thread_id, Command(resume=value), ctx, now, leased=True)

    async def _run(self, thread_id, given, ctx, now, leased: bool = False) -> Reply:
        graph = await self.ready()
        if not leased and not await store.lease(
            self.maker, thread_id, now, self.settings.action_lease_seconds
        ):
            raise Busy()
        config = {"configurable": {"thread_id": str(thread_id)}}
        try:
            result = await graph.ainvoke(given, config, context=ctx)
        except g.SendUnknown:
            return Reply(
                "Horilla did not confirm in time. Click Confirm again to check: it will "
                "never be sent twice.",
                "unknown",
            )
        except g.StillSending:
            return Reply("That card is being sent right now.", "busy")
        finally:
            if not leased:
                await store.give_back(self.maker, thread_id)
        reply = _reply(result)
        logger.info(
            "action thread=%s kind=%s outcome=%s", thread_id, result.get("kind"), reply.outcome
        )
        if reply.outcome == "sent" and result.get("kind") in ("cancel", "decide"):
            status = result.get("decision") or "withdrawn"
            await self._tell_waiting(ctx.http, ctx.user, result["horilla_request_id"], status, now)
        return reply

    async def _refused(self, user, text: str) -> Reply:
        own = [
            r.card
            for r in await store.rows(
                self.maker, user.employee_id, ("request", "cancel"), ("open",)
            )
            if r.card
        ]
        return Reply(
            text + (" Here is your open card." if own else ""), "refused", own[-1] if own else None
        )

    def _ctx(self, http, user, now, provider=None, message="") -> g.Context:
        return g.Context(
            http=http,
            maker=self.maker,
            user=user,
            now=now,
            card_minutes=self.settings.action_card_minutes,
            provider=provider,
            message=message,
            deadline_s=self.settings.claude_deadline_seconds,
        )


def _same(open_args: dict, wanted: dict) -> bool:
    """An open card's checked details against a new request_leave call's details."""
    return (
        open_args.get("leave_type", "").casefold(),
        open_args.get("start_date"),
        open_args.get("end_date"),
        open_args.get("reason") or "",
    ) == (
        (wanted.get("leave_type") or rules.DEFAULT_LEAVE_TYPE).strip().casefold(),
        wanted["start_date"],
        wanted["end_date"],
        wanted.get("reason") or "",
    )


NOT_OFFERED = "I can't submit, approve or change anything. Please use the Leave page in Horilla."


def _reply(result: dict) -> Reply:
    pending = result.get("__interrupt__") or []
    for paused in pending:
        if "card" in paused.value:
            card = paused.value["card"]
            return Reply(card_text(card), "card", card)
    return Reply(result.get("reply") or "OK.", result.get("outcome") or "refused")


def card_text(card: dict) -> str:
    """What the panel says, and the voice reads, above the card."""
    lines = dict(card["lines"])
    if card["kind"] == "decide":
        return (
            f"{lines['Employee']} asks for {lines['Working days']} days of "
            f"{lines['Leave type']}, {lines['Dates']}. Approve or reject?"
        )
    if card["kind"] == "cancel":
        return (
            f"Cancel your {lines['Leave type']} request for {lines['Dates']}? Say yes or "
            "click Confirm."
        )
    return (
        f"Please check: {lines['Leave type']}, {lines['Dates']}, {lines['Working days']} "
        f"working days, balance {lines['Balance']}. Say yes or click Confirm to send it "
        "to Horilla."
    )


def http_of(app) -> httpx.AsyncClient:
    return app.state.horilla
