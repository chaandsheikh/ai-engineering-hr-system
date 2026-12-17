"""Phase 7: the consent page of the Horilla MCP server ("Authorise access").

An MCP client (Claude Code, ChatGPT) sends the person's browser here from the MCP server's
/authorize. Horilla's normal login comes first (login_required). The page shows which app asks,
what it may read and where the answer goes. On "Authorise access" the bridge mints a Horilla
token for the signed-in person, exactly as it does for the chat panel, and hands it to the MCP
server server-to-server with the shared secret; the server confirms who it is with Horilla and
sends the browser back to the app with a one-time code. "Deny" sends it back with an error.

Phase 7.2 adds the confirm page of request_leave. The MCP tool only opens a card; its link
brings the person here, behind Horilla's normal login. The page reads the card from hr-assistant
with the visitor's own short-lived token: hr-assistant shows it only to its owner. Confirm or
Cancel go to the panel's own press route with the card's id and hash, so the Phase 6 checks
(owner, details, expiry, used, request key) decide, exactly as for a click in the panel.

Nothing is stored in Horilla: no table, no setting, no change to its login or permissions.
The pages cannot be framed (clickjacking) and the buttons need Horilla's CSRF token."""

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

from ai_assistant import views

logger = logging.getLogger(__name__)

# The MCP server's sign-in lasts 11 h 55 min; the person's Horilla token a little longer, 12 hours,
# so a working day needs one sign-in. Horilla logout ends the MCP sign-in at once (signals.py).
MCP_TOKEN_LIFETIME = timedelta(hours=12)
TIMEOUT_SECONDS = 5
SCOPES = {
    "hr.leave.read": "Read your own leave balance, your own leave requests and your own job details",
    "hr.leave.request": "Prepare leave requests for you: nothing is sent until you click "
    "Confirm on a Horilla page",
}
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
            can_request="hr.leave.request" in info.get("scopes", []),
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


# ---- Phase 7.2: the confirm page of request_leave -------------------------------------------------

NOT_YOURS = "This confirm link belongs to someone else. Nothing was sent."
GONE = (
    "This leave request card is no longer open: it was already used, changed or has expired. "
    "Nothing more was sent. To request leave, ask again in the app."
)


def _confirm_page(request, status=200, **context):
    """`state` (on <main data-outcome>) tells a test client what happened without reading the words."""
    response = render(request, "ai_assistant/mcp_confirm.html", context, status=status)
    response["Referrer-Policy"] = "same-origin"  # see _page
    return response


def _assistant(request, method, path, payload=None):
    """hr-assistant, as the signed-in person (their own 5-minute token); None if unreachable."""
    base_url = getattr(settings, "AI_ASSISTANT_URL", "").rstrip("/")
    if not base_url or not _secret():
        return None
    headers = {
        "X-Assistant-Secret": _secret(),
        "X-Horilla-Token": views._short_lived_token(request.user),
    }
    try:
        return requests.request(
            method, f"{base_url}{path}", headers=headers, json=payload, timeout=views.TIMEOUT_SECONDS
        )
    except requests.RequestException as exc:
        logger.warning("AI assistant unreachable: %s", type(exc).__name__)
        return None


@never_cache
@xframe_options_deny
@login_required
@csrf_protect
@require_http_methods(["GET", "POST"])
def confirm(request, thread):
    found = _assistant(request, "GET", f"/v1/actions/{thread}")
    if found is None:
        return _confirm_page(request, status=503, error=views.UNAVAILABLE, state="unavailable")
    if found.status_code == 403:
        return _confirm_page(request, status=403, error=NOT_YOURS, state="not_yours")
    if found.status_code != 200:
        return _confirm_page(request, status=404, error=GONE, state="gone")
    info = found.json()
    card = info.get("card") or {}
    # retry: a Confirm was given but Horilla's answer was lost. Confirm again only checks and
    # sends at most once (the request key); Cancel no longer applies.
    retry = bool(info.get("retry"))
    if (
        card.get("card_id") != request.GET.get("card")
        or card.get("kind") != "request"
        or not (info.get("open") or retry)
    ):
        return _confirm_page(request, status=410, error=GONE, state="gone")
    if request.method == "GET":
        return _confirm_page(request, lines=card.get("lines", []), retry=retry)
    said = "yes" if request.POST.get("decision") == "confirm" or retry else "no"
    body = {"card_id": card["card_id"], "hash": card["hash"], "answer": said}
    sent = _assistant(request, "POST", f"/v1/actions/{thread}", body)
    if sent is None or sent.status_code != 200:
        return _confirm_page(request, status=503, error=views.UNAVAILABLE, state="unavailable")
    reply = sent.json()
    logger.info("MCP leave request card answered: %s", reply.get("outcome"))
    return _confirm_page(request, done=reply.get("reply", ""), outcome=reply.get("outcome"))
