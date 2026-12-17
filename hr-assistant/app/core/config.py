from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_WHISPER_PROMPT = (
    "Questions about annual leave, sick leave, leave balance, leave requests, "
    "attendance and job details."
)


class Settings(BaseSettings):
    """Every setting comes from the environment or the .env file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Horilla is reached over the Docker network. Its ALLOWED_HOSTS does not list the
    # service name, so requests carry Horilla's own public host name in the Host header.
    horilla_base_url: str = "http://web:8000"
    horilla_host_header: str | None = None
    assistant_shared_secret: SecretStr = Field(min_length=32)
    assistant_database_url: SecretStr
    anthropic_api_key: SecretStr | None = None
    claude_model: str = "claude-sonnet-5-5"
    # Phase 2: Claude picks an approved read-only tool. Without a key the rules answer alone.
    claude_enabled: bool = True
    claude_effort: Literal["low", "medium", "high", "xhigh", "max"] = "low"
    claude_max_tokens: int = 1024
    claude_max_rounds: int = 4
    # Whole Claude path, all rounds and tool calls; kept under the bridge's 10-second timeout so
    # a slow answer still drops back to the rules in time.
    claude_deadline_seconds: float = 6.5
    request_timeout_seconds: float = 10
    db_pool_size: int = 5
    retention_days: int = Field(default=30, ge=1)
    # Chat memory (Phase 4, docs/MEMORY.md). The budget is for Claude's first call: rules, tools,
    # notes and question. This question's tool results come on top and are never cut.
    context_token_budget: int = Field(default=4000, ge=1000)
    chat_quiet_minutes: int = Field(default=30, ge=1)

    # Voice (Phase 1): local speech to text with faster-whisper on the CPU. Audio never leaves
    # this process. The model is chosen by the evaluation in tests/voice_eval (README).
    voice_enabled: bool = True
    whisper_model: str = "base.en"
    whisper_compute_type: str = "int8"
    whisper_cpu_threads: int = 2
    whisper_beam_size: int = 1
    whisper_initial_prompt: str = DEFAULT_WHISPER_PROMPT
    # Where model files are kept (a named Docker volume); None = the Hugging Face cache.
    whisper_download_root: str | None = None
    # Load the model in the background at start-up (compose turns this on) so the first voice
    # question is not slow.
    whisper_preload: bool = False
    voice_max_bytes: int = Field(default=1_000_000, gt=0, le=10_000_000)
    voice_max_seconds: float = Field(default=30, gt=0, le=60)
    voice_timeout_seconds: float = 20

    # Policy documents (Phase 3). Files and search models live in named volumes.
    policy_files_dir: str = "policy-files"
    policy_model_cache: str | None = None
    policy_model_threads: int = 2
    policy_preload: bool = False
    policy_max_bytes: int = 10 * 1024 * 1024
    # The rerank score a passage needs before it counts as an answer. Calibrated on
    # tests/rag_eval (docs/RAG.md); raise it and "I can't find that" comes more often.
    policy_min_score: float = -8.0
    policy_top_k: int = Field(default=5, ge=3, le=5)

    # Actions with approvals (Phase 6, docs/ACTIONS.md). A card is valid this long; one run of an
    # action's graph holds its lease at most this long, in case the process stops in the middle.
    action_card_minutes: int = Field(default=10, ge=1, le=60)
    # Long enough for a send's five Horilla calls at their 10-second timeout, and some.
    action_lease_seconds: float = Field(default=120, gt=0)

    # MCP server (Phase 7, docs/MCP.md). Its public address is the OAuth issuer and, with /mcp,
    # the resource every token is bound to. The consent page lives in Horilla's bridge.
    mcp_public_url: str = "http://localhost:8200"
    # request_leave (7.2) opens Phase 6 cards, which only an assistant with a Claude key confirms.
    # hr-mcp is told so by compose without being given the key: it never calls Claude.
    mcp_request_leave: bool = False
    horilla_public_url: str = "http://localhost:8000"
    # How hr-assistant itself reaches the MCP server (Agent SDK trial), inside Docker.
    mcp_internal_url: str = "http://hr-mcp:8200"
    # Extra Host headers the MCP server answers to (a tunnel's host name); localhost always.
    mcp_allowed_hosts: list[str] = []
    # Redirect addresses a client may register besides http://localhost and http://127.0.0.1.
    mcp_allowed_redirects: list[str] = []
    # One sign-in lasts this long (12 hours less 5 minutes: a working day without signing in
    # again); the bridge mints the person's Horilla token for 12 hours. Logout ends it at once.
    mcp_session_minutes: int = Field(default=715, ge=5, le=715)
    mcp_tool_timeout_seconds: float = Field(default=5, gt=0, le=30)
    mcp_calls_per_minute: int = Field(default=30, ge=1, le=600)
    mcp_max_input_bytes: int = Field(default=1024, ge=2, le=16_384)

    # Claude Agent SDK trial (Phase 7, docs/AGENT_SDK_COMPARISON.md). Off by default: the chat
    # panel keeps our own loop. Needs the optional dependency group agent-sdk.
    agent_sdk_enabled: bool = False
    agent_sdk_max_turns: int = Field(default=6, ge=1, le=20)
    # The whole task: under the bridge's 10-second timeout, so the panel gets a message, not a 504.
    agent_sdk_timeout_seconds: float = Field(default=9, gt=0, le=300)
    agent_sdk_max_tokens: int = Field(default=60_000, ge=1000)
    agent_sdk_max_budget_usd: float = Field(default=0.25, gt=0, le=5)

    @field_validator("mcp_request_leave", mode="before")
    @classmethod
    def _empty_is_off(cls, value):
        return value or False  # compose's ${ANTHROPIC_API_KEY:+true} is "" without a key

    @field_validator("whisper_initial_prompt", mode="before")
    @classmethod
    def _default_when_empty(cls, value):
        # Compose passes an empty string when the variable is unset: keep the default.
        return value if isinstance(value, str) and value.strip() else DEFAULT_WHISPER_PROMPT


class ConfigError(RuntimeError):
    """Raised at start-up with a plain list of what is missing or wrong."""


@lru_cache
def get_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        problems = ", ".join(
            f"{'_'.join(str(p) for p in e['loc']).upper()} ({e['msg']})" for e in exc.errors()
        )
        raise ConfigError(f"hr-assistant configuration is incomplete: {problems}") from None
