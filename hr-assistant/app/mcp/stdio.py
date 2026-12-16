"""The same two tools over stdio, for a local test only (MCP Inspector, a quick check).

    HORILLA_TOKEN=<your own Horilla access token> uv run python -m app.mcp.stdio

Who you are is still Horilla's answer for that token (/api/v1/mobile/home/); there is no OAuth
here because nothing leaves your machine. Never deployed: compose runs Streamable HTTP only."""

import asyncio
import os
import sys
import time

from mcp.server.stdio import stdio_server

from app.clients.horilla import HorillaError, make_http_client
from app.core.config import get_settings
from app.core.identity import who_is
from app.mcp.server import HorillaTools
from app.mcp.store import MemoryStore, Sealer, Session


async def main() -> None:
    settings = get_settings()
    token = os.environ.get("HORILLA_TOKEN", "")
    store = MemoryStore(Sealer(settings.assistant_shared_secret.get_secret_value()))
    async with make_http_client(settings) as http:
        try:
            who = await who_is(http, token)
        except HorillaError:
            sys.exit("Horilla did not accept HORILLA_TOKEN.")
        session = Session("stdio", who.employee_id, who.name, who.role, token,
                          "stdio", ["hr.leave.read"], time.time() + 3600)  # fmt: skip
        tools = HorillaTools(settings, store, http)
        server = tools.server()

        async def call(ctx, params):
            return await tools.call(session, params.name, params.arguments)

        server = type(server)(
            "horilla-hr", instructions=server.instructions,
            on_list_tools=tools.on_list_tools, on_call_tool=call,
        )  # fmt: skip
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
