import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    # extra="forbid": a client cannot smuggle in an employee id, role or conversation id.
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2000)


class Source(BaseModel):
    document: str
    version: str
    section: str | None
    title: str


class ChatResponse(BaseModel):
    reply: str
    intent: str
    conversation_id: uuid.UUID | None
    history_saved: bool
    # "rules", "claude" or "rules_fallback"; the approved tools that were run.
    route: str = "rules"
    tools_used: list[str] = []
    # The policy sections the answer rests on, built by our code from what it retrieved.
    sources: list[Source] = []
    # Phase 6: a card with the exact details of an action, waiting for a yes (docs/ACTIONS.md).
    card: dict | None = None


class VoiceResponse(ChatResponse):
    # "answered": the transcript went through the normal chat path.
    # "no_speech": nothing was recognised; nothing was answered or stored.
    outcome: str
    transcript: str


class HistoryMessage(BaseModel):
    role: str
    content: str
    created_at: datetime


class HistoryResponse(BaseModel):
    conversation_id: uuid.UUID | None
    messages: list[HistoryMessage]
