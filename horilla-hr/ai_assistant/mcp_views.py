"""Phase 7: the consent page of the Horilla MCP server ("Authorise access").

An MCP client (Claude Code, ChatGPT) sends the person's browser here from the MCP server's
/authorize. Horilla's normal login comes first (login_required). The page shows which app asks,
what it may read and where the answer goes. On "Authorise access" the bridge mints a Horilla
token for the signed-in person, exactly as it does for the chat panel, and hands it to the MCP
server server-to-server with the shared secret; the server confirms who it is with Horilla and
sends the browser back to the app with a one-time code. "Deny" sends it back with an error.

Nothing is stored in Horilla: no table, no setting, no change to its login or permissions.
The page cannot be framed (clickjacking) and the buttons need Horilla's CSRF token."""

import logging
import os
from datetime import timedelta
from urllib.parse import urlparse

import requests
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.clickjacking import xframe_options_deny
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from rest_framework_simplejwt.tokens import AccessToken

logger = logging.getLogger(__name__)

# The MCP server's sign-in lasts 55 minutes; the person's Horilla token a little longer.
MCP_TOKEN_LIFETIME = timedelta(minutes=60)
TIMEOUT_SECONDS = 5
SCOPES = {"hr.leave.read": "Read your own leave balance, your own leave requests and your own job details"}
EXPIRED = "This sign-in request has expired or was already used. Start again from the app."


def mcp_url():
    # Our own setting, read here so Horilla's settings file is not changed.
    value = getattr(settings, "AI_ASSISTANT_MCP_URL", "") or os.environ.get(
        "AI_ASSISTANT_MCP_URL", "http://hr-mcp:8200"
    )
    return value.rstrip("/")


def mcp_token(user):
    token = AccessToken.for_user(user)
    token.set_exp(lifetime=MCP_TOKEN_LIFETIME)
    return str(token)


def _secret():
    return getattr(settings, "ASSISTANT_SHARED_SECRET", "")


def _page(request, status=200, **context):
    response = render(request, "ai_assistant/mcp_authorize.html", context, status=status)
    # same-origin, not no-referrer: with no-referrer the browser posts the form with "Origin: null" and
    # Django's CSRF check refuses it. The page's address (with the request id) still never leaves Horilla.
    response["Referrer-Policy"] = "same-origin"
    return response


@never_cache
@xframe_options_deny
@login_required
@csrf_protect
@require_http_methods(["GET", "POST"])
def authorize(request):
    request_id = (request.GET.get("request") or request.POST.get("request") or "")[:64]
    if not request_id or not _secret():
        return _page(request, status=400, error=EXPIRED)
    headers = {"X-Assistant-Secret": _secret()}
    if request.method == "GET":
        try:
            response = requests.get(
                f"{mcp_url()}/oauth/bridge/request/{request_id}",
                headers=headers,
                timeout=TIMEOUT_SECONDS,
            )
        except requests.RequestException as exc:
            logger.warning("MCP server unreachable: %s", type(exc).__name__)
            return _page(request, status=503, error="The sign-in service is not available.")
        if response.status_code != 200:
            return _page(request, status=400, error=EXPIRED)
        info = response.json()
        return _page(
            request,
            request_id=request_id,
            client_name=info.get("client_name", "An app"),
            redirect_host=urlparse(info.get("redirect_uri", "")).netloc,
            scopes=[SCOPES.get(s, s) for s in info.get("scopes", [])],
            user_name=request.user.get_full_name() or request.user.get_username(),
        )
    decision = "allow" if request.POST.get("decision") == "allow" else "deny"
    body = {"request": request_id, "decision": decision}
    if decision == "allow":
        body["horilla_token"] = mcp_token(request.user)
    try:
        response = requests.post(
            f"{mcp_url()}/oauth/bridge/approve",
            headers=headers,
            json=body,
            timeout=TIMEOUT_SECONDS,
        )
    except requests.RequestException as exc:
        logger.warning("MCP server unreachable: %s", type(exc).__name__)
        return _page(request, status=503, error="The sign-in service is not available.")
    if response.status_code != 200:
        return _page(request, status=400, error=EXPIRED)
    target = str(response.json().get("redirect", ""))
    if urlparse(target).scheme not in ("http", "https"):
        return _page(request, status=400, error=EXPIRED)
    logger.info("MCP access %s", "authorised" if decision == "allow" else "denied")
    # The address the app registered, checked by the MCP server: not chosen by this request.
    return HttpResponseRedirect(target)
