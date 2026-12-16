"""What the MCP sign-in keeps, in the assistant's own database (never horilla_db).

  mcp_client   clients that registered themselves (OAuth Dynamic Client Registration)
  mcp_pending  an authorization request waiting for the person to click Authorise (10 minutes)
  mcp_code     a one-time code after the click (5 minutes, single use)
  mcp_token    one sign-in: our own access token (stored as a SHA-256 hash, never as text),
               who it is for, and that person's Horilla token, encrypted
  mcp_audit    one line per tool call: who, which tool, when, the outcome. No text, no tokens

The Horilla token is minted by the bridge at the click, for that person only, and is used only
by this server to call Horilla as them. It is never returned to a client."""

import base64
import hashlib
import json
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

import sqlalchemy as sa
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.ext.asyncio import AsyncEngine

metadata = sa.MetaData()
STAMP = sa.DateTime(timezone=True)

clients = sa.Table(
    "mcp_client",
    metadata,
    sa.Column("client_id", sa.String(), primary_key=True),
    sa.Column("info", sa.Text(), nullable=False),
    sa.Column("created_at", STAMP, nullable=False),
)
pending = sa.Table(
    "mcp_pending",
    metadata,
    sa.Column("id", sa.String(), primary_key=True),
    sa.Column("data", sa.Text(), nullable=False),
    sa.Column("expires_at", sa.Float(), nullable=False),
)
codes = sa.Table(
    "mcp_code",
    metadata,
    sa.Column("code_hash", sa.String(), primary_key=True),
    sa.Column("data", sa.Text(), nullable=False),  # encrypted: holds the Horilla token
    sa.Column("expires_at", sa.Float(), nullable=False),
)
tokens = sa.Table(
    "mcp_token",
    metadata,
    sa.Column("token_hash", sa.String(), primary_key=True),
    sa.Column("client_id", sa.String(), nullable=False),
    sa.Column("employee_id", sa.Integer(), nullable=False),
    sa.Column("data", sa.Text(), nullable=False),  # encrypted: name, role, Horilla token
    sa.Column("resource", sa.String(), nullable=False),
    sa.Column("scopes", sa.String(), nullable=False),
    sa.Column("expires_at", sa.Float(), nullable=False),
    sa.Column("revoked", sa.Boolean(), nullable=False, server_default=sa.false()),
)
audit = sa.Table(
    "mcp_audit",
    metadata,
    sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
    sa.Column("at", STAMP, nullable=False),
    sa.Column("employee_id", sa.Integer()),
    sa.Column("user_name", sa.String()),
    sa.Column("client_id", sa.String()),
    sa.Column("tool", sa.String(), nullable=False),
    sa.Column("outcome", sa.String(), nullable=False),
    sa.Column("ms", sa.Integer(), nullable=False),
)


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


class Sealer:
    """Encrypts what holds a Horilla token. The key is derived from ASSISTANT_SHARED_SECRET with
    its own label, so it is never the secret itself and never in the database."""

    def __init__(self, shared_secret: str):
        raw = hashlib.sha256(b"hr-mcp-token-key/v1:" + shared_secret.encode()).digest()
        self._fernet = Fernet(base64.urlsafe_b64encode(raw))

    def seal(self, data: dict) -> str:
        return self._fernet.encrypt(json.dumps(data).encode()).decode()

    def open(self, text: str) -> dict | None:
        try:
            return json.loads(self._fernet.decrypt(text.encode()))
        except (InvalidToken, ValueError):
            return None


@dataclass(frozen=True)
class Session:
    """One sign-in, as the tool calls need it."""

    client_id: str
    employee_id: int
    name: str
    role: str
    horilla_token: str = field(repr=False)
    resource: str
    scopes: list[str]
    expires_at: float


@dataclass(frozen=True)
class AuditLine:
    at: datetime
    employee_id: int | None
    user_name: str | None
    client_id: str | None
    tool: str
    outcome: str
    ms: int

    def text(self) -> str:
        return f"{self.user_name or 'unknown'} / {self.tool} / {self.outcome}"


class MemoryStore:
    """The same behaviour in memory, for tests and the stdio check."""

    def __init__(self, sealer: Sealer, clock=time.time):
        self.sealer, self.clock = sealer, clock
        self.clients: dict[str, str] = {}
        self.pending: dict[str, tuple[dict, float]] = {}
        self.codes: dict[str, tuple[str, float]] = {}
        self.tokens: dict[str, dict] = {}
        self.audit_lines: deque[AuditLine] = deque(maxlen=10_000)

    async def get_client(self, client_id: str) -> str | None:
        return self.clients.get(client_id)

    async def save_client(self, client_id: str, info: str) -> None:
        self.clients[client_id] = info

    async def save_pending(self, request_id: str, data: dict, expires_at: float) -> None:
        self.pending[request_id] = (data, expires_at)

    async def peek_pending(self, request_id: str) -> dict | None:
        item = self.pending.get(request_id)
        return item[0] if item and item[1] > self.clock() else None

    async def take_pending(self, request_id: str) -> dict | None:
        item = self.pending.pop(request_id, None)
        return item[0] if item and item[1] > self.clock() else None

    async def save_code(self, code_hash: str, data: dict, expires_at: float) -> None:
        self.codes[code_hash] = (self.sealer.seal(data), expires_at)

    async def peek_code(self, code_hash: str) -> dict | None:
        item = self.codes.get(code_hash)
        return self.sealer.open(item[0]) if item and item[1] > self.clock() else None

    async def take_code(self, code_hash: str) -> dict | None:
        item = self.codes.pop(code_hash, None)
        return self.sealer.open(item[0]) if item and item[1] > self.clock() else None

    async def save_token(self, token_hash: str, session: Session) -> None:
        self.tokens[token_hash] = {
            "client_id": session.client_id,
            "employee_id": session.employee_id,
            "data": self.sealer.seal(_private(session)),
            "resource": session.resource,
            "scopes": " ".join(session.scopes),
            "expires_at": session.expires_at,
            "revoked": False,
        }

    async def get_token(self, token_hash: str) -> Session | None:
        row = self.tokens.get(token_hash)
        return _session(row, self.sealer, self.clock())

    async def revoke_token(self, token_hash: str) -> None:
        if token_hash in self.tokens:
            self.tokens[token_hash]["revoked"] = True

    async def revoke_employee(self, employee_id: int) -> int:
        now = self.clock()
        hit = [
            r
            for r in self.tokens.values()
            if r["employee_id"] == employee_id and not r["revoked"] and r["expires_at"] > now
        ]
        for row in hit:
            row["revoked"] = True
        return len(hit)

    async def add_audit(self, line: AuditLine) -> None:
        self.audit_lines.append(line)

    async def recent_audit(self, limit: int = 50) -> list[AuditLine]:
        return list(self.audit_lines)[-limit:]

    async def purge(self) -> None:
        now = self.clock()
        self.pending = {k: v for k, v in self.pending.items() if v[1] > now}
        self.codes = {k: v for k, v in self.codes.items() if v[1] > now}
        self.tokens = {k: v for k, v in self.tokens.items() if v["expires_at"] > now}


class SqlStore:
    """The production store: the assistant's own PostgreSQL (migration 0005)."""

    def __init__(self, engine: AsyncEngine, sealer: Sealer, clock=time.time):
        self.engine, self.sealer, self.clock = engine, sealer, clock

    async def _one(self, query):
        async with self.engine.connect() as conn:
            return (await conn.execute(query)).mappings().first()

    async def _run(self, query) -> int:
        async with self.engine.begin() as conn:
            return (await conn.execute(query)).rowcount

    async def get_client(self, client_id: str) -> str | None:
        row = await self._one(sa.select(clients.c.info).where(clients.c.client_id == client_id))
        return row["info"] if row else None

    async def save_client(self, client_id: str, info: str) -> None:
        await self._run(
            clients.insert().values(client_id=client_id, info=info, created_at=datetime.now(UTC))
        )

    async def save_pending(self, request_id: str, data: dict, expires_at: float) -> None:
        await self._run(
            pending.insert().values(id=request_id, data=json.dumps(data), expires_at=expires_at)
        )

    async def peek_pending(self, request_id: str) -> dict | None:
        row = await self._one(
            sa.select(pending.c.data).where(
                pending.c.id == request_id, pending.c.expires_at > self.clock()
            )
        )
        return json.loads(row["data"]) if row else None

    async def take_pending(self, request_id: str) -> dict | None:
        # DELETE ... RETURNING: exactly one caller gets it, however many click at once.
        row = await self._take(
            pending.delete()
            .where(pending.c.id == request_id, pending.c.expires_at > self.clock())
            .returning(pending.c.data)
        )
        return json.loads(row["data"]) if row else None

    async def _take(self, query):
        async with self.engine.begin() as conn:
            return (await conn.execute(query)).mappings().first()

    async def save_code(self, code_hash: str, data: dict, expires_at: float) -> None:
        await self._run(
            codes.insert().values(
                code_hash=code_hash, data=self.sealer.seal(data), expires_at=expires_at
            )
        )

    async def peek_code(self, code_hash: str) -> dict | None:
        row = await self._one(
            sa.select(codes.c.data).where(
                codes.c.code_hash == code_hash, codes.c.expires_at > self.clock()
            )
        )
        return self.sealer.open(row["data"]) if row else None

    async def take_code(self, code_hash: str) -> dict | None:
        row = await self._take(
            codes.delete()
            .where(codes.c.code_hash == code_hash, codes.c.expires_at > self.clock())
            .returning(codes.c.data)
        )
        return self.sealer.open(row["data"]) if row else None

    async def save_token(self, token_hash: str, session: Session) -> None:
        await self._run(
            tokens.insert().values(
                token_hash=token_hash,
                client_id=session.client_id,
                employee_id=session.employee_id,
                data=self.sealer.seal(_private(session)),
                resource=session.resource,
                scopes=" ".join(session.scopes),
                expires_at=session.expires_at,
                revoked=False,
            )
        )

    async def get_token(self, token_hash: str) -> Session | None:
        row = await self._one(sa.select(tokens).where(tokens.c.token_hash == token_hash))
        return _session(dict(row) if row else None, self.sealer, self.clock())

    async def revoke_token(self, token_hash: str) -> None:
        await self._run(
            tokens.update().where(tokens.c.token_hash == token_hash).values(revoked=True)
        )

    async def revoke_employee(self, employee_id: int) -> int:
        return await self._run(
            tokens.update()
            .where(
                tokens.c.employee_id == employee_id,
                tokens.c.revoked.is_(False),
                tokens.c.expires_at > self.clock(),
            )
            .values(revoked=True)
        )

    async def add_audit(self, line: AuditLine) -> None:
        await self._run(audit.insert().values(**asdict(line)))

    async def recent_audit(self, limit: int = 50) -> list[AuditLine]:
        async with self.engine.connect() as conn:
            rows = (
                (await conn.execute(sa.select(audit).order_by(audit.c.id.desc()).limit(limit)))
                .mappings()
                .all()
            )
        return [AuditLine(**{k: v for k, v in r.items() if k != "id"}) for r in reversed(rows)]

    async def purge(self) -> None:
        now = self.clock()
        async with self.engine.begin() as conn:
            await conn.execute(pending.delete().where(pending.c.expires_at <= now))
            await conn.execute(codes.delete().where(codes.c.expires_at <= now))
            await conn.execute(tokens.delete().where(tokens.c.expires_at <= now))


def _private(session: Session) -> dict:
    return {"name": session.name, "role": session.role, "horilla_token": session.horilla_token}


def _session(row: dict | None, sealer: Sealer, now: float) -> Session | None:
    if not row or row["revoked"] or row["expires_at"] <= now:
        return None
    private = sealer.open(row["data"])
    if private is None:
        return None
    return Session(
        client_id=row["client_id"],
        employee_id=int(row["employee_id"]),
        name=private["name"],
        role=private["role"],
        horilla_token=private["horilla_token"],
        resource=row["resource"],
        scopes=row["scopes"].split(),
        expires_at=float(row["expires_at"]),
    )
