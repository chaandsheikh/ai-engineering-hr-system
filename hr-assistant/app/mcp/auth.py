"""MCP sign-in (docs/ADR-010-mcp-sign-in.md): the smallest OAuth 2.1 authorization server that
follows the MCP authorization rules (2026-07-28) without touching Horilla's core or database.

  1. A client (Claude Code, ChatGPT) calls /mcp, gets 401 with the resource metadata, registers
     itself (/register) and opens /authorize with PKCE (S256) and resource=<this server>/mcp.
  2. authorize() keeps the request for 10 minutes and sends the browser to the bridge's consent
     page in Horilla: Horilla's normal login, then "Authorise access" or "Deny".
  3. The bridge mints a Horilla token for the signed-in person (as it already does for the chat
     panel) and posts it here with the shared secret (/oauth/bridge/approve). Who the person is
     comes from Horilla's /api/v1/mobile/home/ for that token, never from the request.
  4. The browser goes back to the client with a one-time code; /token swaps it, with the PKCE
     verifier, for OUR token: random, short-lived, bound to this server only. No refresh token.
  5. A tool call carries our token. It is checked here and never sent anywhere; Horilla gets
     the person's own Horilla token, so Horilla checks every permission, as in every phase.

There is no admin or service account. The shared secret only lets the bridge hand over the token
of somebody who just clicked Authorise, and lets hr-assistant swap the token of the person it is
answering right now (/oauth/internal/token, the Agent SDK trial)."""

import json
import logging
import secrets
import time
from urllib.parse import urlparse

import httpx
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from app.clients.horilla import HorillaError
from app.core.config import Settings
from app.core.identity import who_is
from app.mcp.store import Session, digest

logger = logging.getLogger(__name__)

SCOPE = "hr.leave.read"  # every tool call needs it
REQUEST_SCOPE = "hr.leave.request"  # request_leave also needs this one (Phase 7.2)
SCOPES = [SCOPE, REQUEST_SCOPE]
PENDING_SECONDS = 600
CODE_SECONDS = 300
INTERNAL_CLIENT = "hr-assistant-agent-sdk"
INTERNAL_SECONDS = 300
LOOPBACK = {"localhost", "127.0.0.1", "[::1]", "::1"}


class HorillaOAuth:
    """OAuthAuthorizationServerProvider for the MCP SDK's /authorize, /token, /register, /revoke."""

    def __init__(self, settings: Settings, store, http: httpx.AsyncClient, clock=time.time):
        self.settings, self.store, self.http, self.clock = settings, store, http, clock
        self.issuer = settings.mcp_public_url.rstrip("/")
        self.resource = self.issuer + "/mcp"
        self.secret = settings.assistant_shared_secret.get_secret_value()

    # Clients -------------------------------------------------------------------------------

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        info = await self.store.get_client(client_id)
        if not info:
            return None
        client = OAuthClientInformationFull.model_validate_json(info)
        # What a client may ask for is this server's offer today, not the offer on the day it
        # registered: a client from before hr.leave.request (7.2) can now ask for it. The
        # consent page, where the person sees each scope, stays the gate.
        client.scope = " ".join(SCOPES)
        return client

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        for uri in client_info.redirect_uris or []:
            if not self._redirect_allowed(str(uri)):
                raise RegistrationError(
                    "invalid_redirect_uri", "This redirect address is not on the allow list."
                )
        await self.store.save_client(client_info.client_id, client_info.model_dump_json())
        logger.info("mcp client registered name=%r", (client_info.client_name or "")[:60])

    def _redirect_allowed(self, uri: str) -> bool:
        if uri in self.settings.mcp_allowed_redirects:
            return True
        parts = urlparse(uri)
        return parts.scheme == "http" and parts.hostname in LOOPBACK

    # Authorization -------------------------------------------------------------------------

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams):
        if params.resource != self.resource:
            # RFC 8707: a token is only ever made for this server.
            raise AuthorizeError("invalid_target", "resource must be this server's /mcp address.")
        scopes = params.scopes or SCOPES
        if SCOPE not in scopes or not set(scopes) <= set(SCOPES):
            raise AuthorizeError(
                "invalid_scope", f"Ask for {SCOPE}, and {REQUEST_SCOPE} if needed."
            )
        request_id = secrets.token_urlsafe(24)
        await self.store.save_pending(
            request_id,
            {
                "client_id": client.client_id,
                "client_name": (client.client_name or "An MCP client")[:80],
                "redirect_uri": str(params.redirect_uri),
                "explicit": params.redirect_uri_provided_explicitly,
                "code_challenge": params.code_challenge,
                "state": params.state,
                "scopes": scopes,
                "resource": self.resource,
            },
            self.clock() + PENDING_SECONDS,
        )
        consent = self.settings.horilla_public_url.rstrip("/") + "/ai-assistant/mcp/authorize/"
        return f"{consent}?request={request_id}"

    async def load_authorization_code(self, client, authorization_code: str):
        data = await self.store.peek_code(digest(authorization_code))
        if not data or data["client_id"] != client.client_id:
            return None
        return AuthorizationCode(
            code=authorization_code,
            scopes=data["scopes"],
            expires_at=data["expires_at"],
            client_id=data["client_id"],
            code_challenge=data["code_challenge"],
            redirect_uri=data["redirect_uri"],
            redirect_uri_provided_explicitly=data["explicit"],
            resource=data["resource"],
            subject=str(data["employee_id"]),
        )

    async def exchange_authorization_code(self, client, authorization_code) -> OAuthToken:
        # Taken, not read: a code works once, even when two requests race for it.
        data = await self.store.take_code(digest(authorization_code.code))
        if not data or data["client_id"] != client.client_id:
            raise TokenError("invalid_grant", "authorization code does not exist")
        lifetime = self.settings.mcp_session_minutes * 60
        token = await self._issue(client.client_id, data, lifetime)
        return OAuthToken(access_token=token, expires_in=lifetime, scope=" ".join(data["scopes"]))

    async def _issue(self, client_id: str, who: dict, lifetime: int) -> str:
        token = secrets.token_urlsafe(32)
        await self.store.save_token(
            digest(token),
            Session(
                client_id=client_id,
                employee_id=int(who["employee_id"]),
                name=who["name"],
                role=who["role"],
                horilla_token=who["horilla_token"],
                resource=self.resource,
                scopes=list(who.get("scopes") or [SCOPE]),
                expires_at=self.clock() + lifetime,
            ),
        )
        return token

    async def load_refresh_token(self, client, refresh_token: str):
        return None  # none are issued: after the sign-in ends, the person signs in again

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        raise TokenError("invalid_grant", "refresh tokens are not issued")

    async def load_access_token(self, token: str) -> AccessToken | None:
        session = await self.store.get_token(digest(token))
        if session is None:
            return None
        return AccessToken(
            token=token,
            client_id=session.client_id,
            scopes=session.scopes,
            expires_at=int(session.expires_at),
            resource=session.resource,
            subject=str(session.employee_id),
        )

    async def revoke_token(self, token) -> None:
        await self.store.revoke_token(digest(token.token))

    async def exchange_identity_assertion(self, client, params):
        raise TokenError("unsupported_grant_type", "not supported")

    # Routes for the bridge and hr-assistant (server to server, shared secret) ---------------

    def routes(self) -> list[Route]:
        return [
            Route("/oauth/bridge/request/{request_id}", self.bridge_request, methods=["GET"]),
            Route("/oauth/bridge/approve", self.bridge_approve, methods=["POST"]),
            Route("/oauth/bridge/logout", self.bridge_logout, methods=["POST"]),
            Route("/oauth/internal/token", self.internal_token, methods=["POST"]),
            Route("/oauth/internal/revoke", self.internal_revoke, methods=["POST"]),
        ]

    def _trusted(self, request: Request) -> bool:
        return secrets.compare_digest(request.headers.get("x-assistant-secret", ""), self.secret)

    async def _who(self, horilla_token: str) -> dict | None:
        """Who the token belongs to, as Horilla says (who_is), in the form a code keeps."""
        if not horilla_token or len(horilla_token) > 4096:
            return None
        try:
            user = await who_is(self.http, horilla_token)
        except HorillaError:
            return None
        return {"employee_id": user.employee_id, "name": user.name, "role": user.role,
                "horilla_token": horilla_token}  # fmt: skip

    async def _body(self, request: Request) -> dict:
        raw = await request.body()
        if len(raw) > 8192:
            return {}
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    async def bridge_request(self, request: Request):
        """What the consent page shows: client name, scope and where the code goes."""
        if not self._trusted(request):
            return _error("not allowed", 401)
        data = await self.store.peek_pending(request.path_params["request_id"][:64])
        if data is None:
            return _error("This sign-in request has expired. Start again from the app.", 404)
        return JSONResponse(
            {
                "client_name": data["client_name"],
                "redirect_uri": data["redirect_uri"],
                "scopes": data["scopes"],
                "resource": data["resource"],
            }
        )

    async def bridge_approve(self, request: Request):
        """The person clicked Authorise or Deny on the bridge's page."""
        if not self._trusted(request):
            return _error("not allowed", 401)
        body = await self._body(request)
        data = await self.store.take_pending(str(body.get("request", ""))[:64])
        if data is None:
            return _error("This sign-in request has expired. Start again from the app.", 404)
        if body.get("decision") != "allow":
            logger.info("mcp consent denied")
            return JSONResponse({"redirect": self._back(data, error="access_denied")})
        who = await self._who(str(body.get("horilla_token", "")))
        if who is None:
            return _error("Horilla did not confirm who is signed in.", 401)
        code = secrets.token_urlsafe(32)
        await self.store.save_code(
            digest(code),
            data | who | {"expires_at": self.clock() + CODE_SECONDS},
            self.clock() + CODE_SECONDS,
        )
        logger.info("mcp consent given employee_id=%s", who["employee_id"])
        return JSONResponse({"redirect": self._back(data, code=code)})

    def _back(self, data: dict, **params) -> str:
        # iss (RFC 9207): the client checks the answer came from this server.
        return construct_redirect_uri(
            data["redirect_uri"], state=data["state"], iss=self.issuer, **params
        )

    async def bridge_logout(self, request: Request):
        """Horilla logout (the bridge's logout signal) ends every MCP sign-in of that person."""
        if not self._trusted(request):
            return _error("not allowed", 401)
        who = await self._who(str((await self._body(request)).get("horilla_token", "")))
        if who is None:
            return _error("Horilla did not confirm who is signed in.", 401)
        count = await self.store.revoke_employee(who["employee_id"])
        logger.info(
            "mcp sign-ins ended at logout employee_id=%s count=%s", who["employee_id"], count
        )
        return JSONResponse({"revoked": count})

    async def internal_token(self, request: Request):
        """hr-assistant swaps the token of the person it is answering for a 5-minute MCP token,
        bound to this server (the Agent SDK trial). The Horilla token stays on this side."""
        if not self._trusted(request):
            return _error("not allowed", 401)
        who = await self._who(request.headers.get("x-horilla-token", ""))
        if who is None:
            return _error("Horilla did not confirm who is signed in.", 401)
        token = await self._issue(INTERNAL_CLIENT, who | {"scopes": [SCOPE]}, INTERNAL_SECONDS)
        return JSONResponse({"access_token": token, "expires_in": INTERNAL_SECONDS})

    async def internal_revoke(self, request: Request):
        if not self._trusted(request):
            return _error("not allowed", 401)
        token = str((await self._body(request)).get("token", ""))[:200]
        await self.store.revoke_token(digest(token))
        return JSONResponse({"revoked": True})


def _error(message: str, status: int) -> JSONResponse:
    return JSONResponse({"detail": message}, status_code=status)
