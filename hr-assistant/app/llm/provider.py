"""The only module that imports the Anthropic SDK. Everything else sees plain dicts and two
errors, so the provider can be swapped or mocked without touching the tool loop."""

import logging
import re
from dataclasses import dataclass, field

import anthropic

from app.core.config import Settings

logger = logging.getLogger(__name__)

# Seen now and then after a document that tries to give instructions: the model writes a tool
# call as text ("<invoke name="none"></invoke>"). It means nothing and is not for the reader.
_TOOL_TAG = re.compile(r"</?(?:\w+:)?(?:invoke|function_calls|parameter)\b[^>]*>")


class ProviderUnavailable(Exception):
    """Claude could not answer (no key, network, timeout, rate limit, server error, bad request).
    The caller drops back to the Phase 1 rules."""


class ProviderRefused(Exception):
    """Claude declined the request (stop_reason "refusal")."""


@dataclass
class ProviderReply:
    content: list[dict]  # the assistant blocks, unchanged, to append back to the conversation
    stop_reason: str | None
    input_tokens: int = 0
    output_tokens: int = 0
    tool_calls: list[dict] = field(default_factory=list)  # [{id, name, input}]

    @property
    def text(self) -> str:
        text = "".join(b.get("text", "") for b in self.content if b.get("type") == "text")
        return _TOOL_TAG.sub("", text).strip()

    @property
    def cited(self) -> list[str]:
        """The `source` of every search result the text cites, in order."""
        return [
            c["source"]
            for b in self.content
            if b.get("type") == "text"
            for c in b.get("citations") or []
            if c.get("type") == "search_result_location"
        ]


def _error_type(exc: anthropic.APIStatusError) -> str:
    body = exc.body if isinstance(exc.body, dict) else {}
    error = body.get("error") if isinstance(body.get("error"), dict) else {}
    return str(error.get("type") or "unknown")


class ClaudeProvider:
    def __init__(self, settings: Settings):
        self.model = settings.claude_model
        self.effort = settings.claude_effort
        self.max_tokens = settings.claude_max_tokens
        # No SDK retries: the tool loop has its own deadline and a rules fallback, and a retry
        # would only spend the time the user is waiting.
        self._client = anthropic.AsyncAnthropic(
            api_key=settings.anthropic_api_key.get_secret_value(),
            max_retries=0,
            timeout=settings.claude_deadline_seconds,
        )

    async def create(
        self,
        system: str,
        messages: list[dict],
        tools: list[dict],
        timeout: float,
    ) -> ProviderReply:
        try:
            response = await self._client.with_options(timeout=max(timeout, 0.5)).messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system,
                messages=messages,
                tools=tools,
                tool_choice={"type": "auto"},
                output_config={"effort": self.effort},
            )
        except anthropic.APITimeoutError:
            raise ProviderUnavailable("timeout") from None
        except anthropic.APIConnectionError:
            raise ProviderUnavailable("connection") from None
        except anthropic.RateLimitError:
            raise ProviderUnavailable("rate_limited") from None
        except anthropic.AuthenticationError:
            raise ProviderUnavailable("authentication") from None
        except anthropic.BadRequestError as exc:
            # Our request is wrong (model name, setting, tool schema), not Claude being down: the
            # rules still answer, but this is logged as an error so it is fixed, not ignored.
            logger.error("claude rejected the request status=400 type=%s", _error_type(exc))
            raise ProviderUnavailable("bad_request") from None
        except anthropic.APIStatusError as exc:
            raise ProviderUnavailable(f"http_{exc.status_code}") from None

        if response.stop_reason == "refusal":
            raise ProviderRefused(getattr(response.stop_details, "category", None) or "refusal")
        content = [b.model_dump(exclude_none=True) for b in response.content]
        return ProviderReply(
            content=content,
            stop_reason=response.stop_reason,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            tool_calls=[
                {"id": b["id"], "name": b["name"], "input": b.get("input")}
                for b in content
                if b.get("type") == "tool_use"
            ],
        )

    async def aclose(self) -> None:
        await self._client.close()


def make_provider(settings: Settings) -> ClaudeProvider | None:
    """None when no key is configured: the assistant then runs on the Phase 1 rules only."""
    key = settings.anthropic_api_key
    if not settings.claude_enabled or key is None or not key.get_secret_value().strip():
        return None
    return ClaudeProvider(settings)
