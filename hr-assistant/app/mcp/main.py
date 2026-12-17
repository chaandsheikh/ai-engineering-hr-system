"""The Horilla MCP server as its own process (compose service hr-mcp, port 8200).

  uvicorn app.mcp.main:app --port 8200       Streamable HTTP, stateless, JSON answers
  python -m app.mcp.stdio                    a local test only (no sign-in; see that file)

Routes: /mcp (the tools, behind our OAuth token), the OAuth endpoints of the MCP SDK (/authorize,
/token, /register, /revoke, /.well-known/...), the bridge's server-to-server routes (/oauth/...)
and /health. It loads no speech or search model: it only needs Horilla and its own tables."""

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from urllib.parse import urlparse

import httpx
from mcp.server.auth.provider import ProviderTokenVerifier
from mcp.server.auth.routes import create_protected_resource_routes
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy.ext.asyncio import async_sessionmaker
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from app.actions.service import Actions
from app.clients.horilla import make_http_client
from app.core.config import Settings, get_settings
from app.core.logging import setup_logging
from app.db.session import make_engine
from app.mcp.auth import SCOPE, SCOPES, HorillaOAuth
from app.mcp.server import HorillaTools
from app.mcp.store import Sealer, SqlStore

logger = logging.getLogger(__name__)


def build_app(
    settings: Settings, store=None, http: httpx.AsyncClient | None = None, actions=None
) -> Starlette:
    """store, http and actions are given in tests (MemoryStore, a mocked Horilla, the Phase 6
    actions on a test database); otherwise made here. None connects before first use.

    request_leave needs the Phase 6 actions, which are on only when hr-assistant has a Claude key
    (the Phase 6 rule: without one the panel offers no action, and nobody could confirm a card).
    MCP_REQUEST_LEAVE says so; compose sets it from the key without handing the key over."""
    engine = None if store is not None else make_engine(settings)
    if store is None:
        store = SqlStore(engine, Sealer(settings.assistant_shared_secret.get_secret_value()))
    if actions is None and engine is not None and settings.mcp_request_leave:
        actions = Actions(settings, async_sessionmaker(engine, expire_on_commit=False))
    own_http = http is None
    http = http or make_http_client(settings)
    oauth = HorillaOAuth(settings, store, http)
    tools = HorillaTools(settings, store, http, actions)
    server = tools.server()

    public = urlparse(settings.mcp_public_url)
    hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*", "hr-mcp:*", public.netloc]
    hosts += settings.mcp_allowed_hosts
    origins = ["http://127.0.0.1:*", "http://localhost:*", f"{public.scheme}://{public.netloc}"]
    inner = server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        # 64 KiB: far above any call to tools without arguments.
        max_request_body_size=65_536,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins
        ),
        auth=AuthSettings(
            issuer_url=oauth.issuer,
            resource_server_url=oauth.resource,
            required_scopes=[SCOPE],
            validate_token_resource=True,
            client_registration_options=ClientRegistrationOptions(
                enabled=True, valid_scopes=SCOPES, default_scopes=SCOPES
            ),
            revocation_options=RevocationOptions(enabled=True),
        ),
        token_verifier=ProviderTokenVerifier(oauth),
        auth_server_provider=oauth,
        custom_starlette_routes=[*oauth.routes(), Route("/health", _health, methods=["GET"])],
    )

    @asynccontextmanager
    async def lifespan(app):
        cleaning = asyncio.create_task(_purge(store))
        # The MCP SDK's session manager: a mounted app's lifespan does not run by itself.
        async with inner.router.lifespan_context(inner):
            yield
        cleaning.cancel()
        if actions is not None:
            await actions.close()
        if own_http:
            await http.aclose()
        if engine is not None:
            await engine.dispose()

    # The SDK lists only the scopes every call needs (hr.leave.read) in the resource metadata, and
    # clients ask for what is listed there: so list both, before the SDK's own route.
    metadata = create_protected_resource_routes(
        resource_url=oauth.resource, authorization_servers=[oauth.issuer], scopes_supported=SCOPES
    )
    app = Starlette(routes=[*metadata, Mount("/", app=inner)], lifespan=lifespan)
    app.state.store, app.state.oauth, app.state.tools = store, oauth, tools
    return app


async def _health(request):
    return JSONResponse({"status": "ok"})


async def _purge(store) -> None:
    """Expired requests, codes and sign-ins go every ten minutes."""
    while True:
        with contextlib.suppress(Exception):
            await store.purge()
        await asyncio.sleep(600)


def create_app() -> Starlette:
    setup_logging()
    return build_app(get_settings())


def __getattr__(name):
    # `app` is built on first use, so importing this module (tests) needs no settings.
    if name == "app":
        return create_app()
    raise AttributeError(name)
