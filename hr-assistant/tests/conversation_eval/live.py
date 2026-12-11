"""The fixed conversations with the real Claude, Horilla and policies. Nothing is saved: the chat
is kept here, with the same code the app uses. Costs tokens (about 1 million for all three).

    docker compose run --rm --no-deps -T -v ./tests:/app/tests hr-assistant \\
        python -m tests.conversation_eval.live off whole budget > conversation_live.jsonl

off: no memory. whole: every earlier message sent. budget: the memory as built.
`sizes` instead needs no Claude: the local token count of the long chat in the three modes."""

import asyncio
import json
import logging
import re
import sys
import time
from pathlib import Path

from app.clients.horilla import get_json, make_http_client
from app.core.config import get_settings
from app.core.identity import CurrentUser
from app.db.session import make_engine
from app.llm.provider import ProviderUnavailable, make_provider
from app.policies.search import PolicySearch
from app.services import assistant, context, memory
from app.services.context import Chat, Turn
from app.tools import registry
from tests.conversation_eval.conversations import CONVERSATIONS, LONG

PASSWORD = "Northwind@2026"  # the seeded demo accounts
CHECKPOINTS = (1, 5, 10, 20)
FIXED = assistant.SYSTEM_PROMPT + json.dumps(registry.definitions())


class Recorder:
    """The real provider, counting. In the `whole` mode it also sends every earlier message."""

    def __init__(self, provider):
        self.provider, self.model = provider, provider.model
        self.history, self.answers, self.notes = [], [], []

    async def create(self, system, messages, tools, timeout):
        notes = tools[0]["name"] == "save_notes"
        history = [] if notes else self.history
        reply = await self.provider.create(system, history + messages, tools, timeout)
        (self.notes if notes else self.answers).append((reply.input_tokens, reply.output_tokens))
        return reply


class Conversation:
    def __init__(self, mode, recorder):
        self.mode, self.recorder = mode, recorder
        self.chat, self.turns, self.noted_to = Chat(1), [], 0

    async def add(self, question, answer):
        self.recorder.history += [
            {"role": "user", "content": question},
            {"role": "assistant", "content": answer.reply},
        ] if self.mode == "whole" else []  # fmt: skip
        if self.mode != "budget":
            return
        self.turns.append(Turn(len(self.turns) + 1, question, answer.reply, answer.intent))
        kept = [t for t in self.turns if context.may_be_sent(t)]
        state = self.chat.state
        if kept and kept[-1] is self.turns[-1]:
            raw = await memory._ask(self.recorder, state, kept[-1:], 0)
            state = context.merge_notes(state, raw, question)
        self.chat = Chat(1, state, context.summarise(kept[:-4]), kept[-4:], answer.intent)


async def users(http):
    found = {}
    for name in ("maya", "jordan"):
        account = {"username": f"{name}@northwind.example", "password": PASSWORD}
        token = (await http.post("/api/v1/auth/login/", json=account)).json()["access"]
        home = await get_json(http, "/api/v1/mobile/home/", token)
        person = home["employee"]
        role = home["capabilities"].get("role", "employee")
        found[name] = CurrentUser(int(person["id"]), person["name"], role, {}, token)
    return found


async def play(http, user, policies, provider, mode, label, questions, judge):
    settings, recorder = get_settings(), Recorder(provider)
    talk = Conversation(mode, recorder)
    for number, question in enumerate(questions, 1):
        recorder.answers, recorder.notes = [], []
        started = time.perf_counter()
        a = await assistant.answer(
            http, user, question, recorder, settings.claude_max_rounds,
            settings.claude_deadline_seconds, policies,
            talk.chat if mode == "budget" else None, settings.context_token_budget,
        )  # fmt: skip
        seconds = round(time.perf_counter() - started, 2)
        counted = context.build(
            talk.chat if mode == "budget" else None, question, FIXED, settings.context_token_budget
        ).tokens
        await talk.add(question, a)
        row = {"id": label, "mode": mode, "turn": number, "question": question, "reply": a.reply,
               "route": a.route, "tools": a.tools_used, "seconds": seconds, "counted": counted,
               "answer_tokens": recorder.answers, "notes_tokens": recorder.notes}  # fmt: skip
        if number == len(questions):
            row |= judge(a.reply)
        print(json.dumps(row, ensure_ascii=False), flush=True)


def judged(good, bad):
    def judge(reply):
        ok = not good or bool(re.search(good, reply, re.I))
        return {"ok": ok and not (bad and re.search(bad, reply, re.I))}

    return judge


async def main(modes):
    settings = get_settings()
    http, engine = make_http_client(settings), make_engine(settings)
    from sqlalchemy.ext.asyncio import async_sessionmaker

    policies = PolicySearch(http, async_sessionmaker(engine, expire_on_commit=False), settings)
    policies.load()
    provider = make_provider(settings)
    note = {
        "model": settings.claude_model,
        "effort": settings.claude_effort,
        "prompt": assistant.PROMPT_VERSION,
        "budget": settings.context_token_budget,
    }
    print(json.dumps(note), flush=True)
    try:
        # One question first: without it, every row would quietly be the rules' answer.
        await provider.create("Say ok.", [{"role": "user", "content": "ok?"}],
                              registry.definitions(), 20)  # fmt: skip
    except ProviderUnavailable as exc:
        print(json.dumps({"stopped": f"Claude is not available: {exc}"}), flush=True)
        return 1
    people = await users(http)
    for mode in modes:
        for c in CONVERSATIONS:
            questions = [t.ask for t in c.turns]
            await play(http, people[c.who], policies, provider, mode, c.id, questions,
                       judged(c.good, c.bad))  # fmt: skip
        await play(http, people["maya"], policies, provider, mode, "L01", LONG,
                   judged(r"18 December|December 18", ""))  # fmt: skip
    await http.aclose()
    await engine.dispose()
    return 0


def sizes():
    """The first Claude call of the long chat, counted locally. The answers are the recorded ones
    of 11 Dec 2026 where Claude gave them, else a typical 190 characters."""
    recorded = {}
    before = Path(__file__).parents[2] / "docs" / "evidence" / "conversation_before.jsonl"
    for line in before.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r.get("label") == "L01 long" and r.get("mode") == "whole":
            recorded[r["q"]] = r["reply"]
    base, turns = context.tokens(FIXED), []
    print("| Question | Memory off | Whole chat sent | With the budget |\n|---|---|---|---|")
    for number, question in enumerate(LONG, 1):
        chat = Chat(1, {"facts": ["can't take Friday 18 December"]} if turns else {},
                    context.summarise(turns[:-4]), turns[-4:])  # fmt: skip
        off = base + context.tokens(question)
        whole = off + sum(context.tokens(t.question + t.reply) for t in turns)
        built = context.build(chat, question, FIXED, get_settings().context_token_budget)
        if number in CHECKPOINTS:
            print(f"| {number} | {off:,} | {whole:,} | {built.tokens:,} |")
        turns.append(Turn(number, question, recorded.get(question, "x" * 190), "policy"))


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    if sys.argv[1:] == ["sizes"]:
        sizes()
    else:
        sys.exit(asyncio.run(main(sys.argv[1:] or ["off", "whole", "budget"])))
