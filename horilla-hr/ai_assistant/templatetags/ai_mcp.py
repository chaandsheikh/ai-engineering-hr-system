"""Phase 7: the address of the Horilla MCP server, shown in a one-line footer on every signed-in page, so a person
can copy it into Claude Code or another MCP client. Read from AI_ASSISTANT_MCP_PUBLIC_URL (the address the browser
and the client use, not the Docker one), so Horilla's settings file is not changed."""

import os

from django import template
from django.conf import settings

register = template.Library()


@register.simple_tag
def ai_mcp_url():
    return getattr(settings, "AI_ASSISTANT_MCP_PUBLIC_URL", "") or os.environ.get(
        "AI_ASSISTANT_MCP_PUBLIC_URL", "http://localhost:8200/mcp"
    )
