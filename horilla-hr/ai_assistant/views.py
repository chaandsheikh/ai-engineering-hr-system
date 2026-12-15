"""
Authentication bridge between the AI panel and the hr-assistant FastAPI service.

The browser only ever talks to Horilla. For each call this view takes the signed-in
session user, mints a 5-minute access token for that user with Horilla's own JWT
library (the same one /api/v1/auth/login/ uses), and forwards the call with the
shared secret. Neither value reaches the page. No HR logic, no models, no permissions
live here: hr-assistant calls Horilla's API with the token, so Horilla's own rules apply.
"""

import json
import logging
from datetime import timedelta
from urllib.parse import quote

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
)
from rest_framework_simplejwt.tokens import AccessToken

logger = logging.getLogger(__name__)

TOKEN_LIFETIME = timedelta(minutes=5)
TIMEOUT_SECONDS = 10
MAX_MESSAGE_LENGTH = 2000
# Voice: one short clip (hr-assistant enforces the same limit, the 30-second length and the
# format). Transcription runs on a CPU, so voice gets a longer timeout than typed questions.
MAX_VOICE_BYTES = 1_000_000
VOICE_TIMEOUT_SECONDS = 30
# hr-assistant's voice refusals the panel should see, with the bridge's own fixed wording.
VOICE_ERRORS = {
    "too_large": (413, "That recording is too large. Please keep it under 30 seconds."),
    "too_long": (413, "Please keep your question under 30 seconds."),
    "unsupported_format": (415, "That recording format is not supported. Please type instead."),
    "transcription_unavailable": (
        503,
        "Voice input is not available right now. Please type your question.",
    ),
}

# Policy documents: hr-assistant checks permissions, reads and stores them. The bridge only
# bounds the size and passes the bytes on.
MAX_POLICY_BYTES = 10 * 1024 * 1024
POLICY_TIMEOUT_SECONDS = 30
POLICY_ACTIONS = ("publish", "reindex", "withdraw")
# hr-assistant's refusals the page should see, with the bridge's own fixed wording.
POLICY_ERRORS = {
    "forbidden": (403, "You don't have permission to do this."),
    "not_found": (404, "That document does not exist any more."),
    "too_large": (413, "Please choose a file of at most 10 MB."),
    "unsupported_type": (
        415,
        "Please choose a real PDF, Word (.docx) or Markdown file. "
        "This file's contents don't match its name.",
    ),
    "encrypted": (400, "This file is password-protected. Please save it without a password."),
    "damaged": (400, "This file is damaged and cannot be opened."),
    "empty": (400, "This file is empty."),
    "conflict": (
        409,
        "This document can't be changed that way right now. It may still be processing, or "
        "this version may already be published.",
    ),
    "invalid_details": (422, "Please check the details: some are missing or not valid."),
}

UNAVAILABLE = "The assistant is not available right now. Please try again in a minute."


def _error(message, status):
    return JsonResponse({"error": message}, status=status)


def _short_lived_token(user):
    token = AccessToken.for_user(user)
    token.set_exp(lifetime=TOKEN_LIFETIME)
    return str(token)


def _forward(
    request,
    method,
    path,
    payload=None,
    raw=None,
    content_type=None,
    timeout=TIMEOUT_SECONDS,
    errors=None,
):
    """Call hr-assistant as the session user; never pass its status or text through raw."""
    base_url = getattr(settings, "AI_ASSISTANT_URL", "").rstrip("/")
    secret = getattr(settings, "ASSISTANT_SHARED_SECRET", "")
    if not base_url or not secret:
        logger.warning("AI assistant is not configured (AI_ASSISTANT_URL or secret)")
        return _error(UNAVAILABLE, 503)
    headers = {
        "X-Assistant-Secret": secret,
        "X-Horilla-Token": _short_lived_token(request.user),
    }
    body = {"json": payload}
    if raw is not None:
        # Raw bytes, as received; the bridge neither reads, converts nor keeps them.
        body = {"data": raw}
        headers["Content-Type"] = content_type
    try:
        response = requests.request(
            method, f"{base_url}{path}", headers=headers, timeout=timeout, **body
        )
    except requests.Timeout:
        logger.warning("AI assistant timed out after %ss", timeout)
        return _error("The assistant took too long to answer. Please try again.", 504)
    except requests.RequestException as exc:
        logger.warning("AI assistant unreachable: %s", type(exc).__name__)
        return _error(UNAVAILABLE, 503)

    if response.status_code != 200:
        logger.warning("AI assistant answered HTTP %s", response.status_code)
        known = (errors or {}).get(_error_code(response))
        if known:
            return _error(known[1], known[0])
        return _error(UNAVAILABLE, 502)
    try:
        return JsonResponse(response.json())
    except (ValueError, TypeError):  # not JSON, or not an object
        logger.warning("AI assistant sent a reply that is not JSON")
        return _error(UNAVAILABLE, 502)


def _error_code(response):
    try:
        detail = response.json().get("detail")
        return detail.get("code") if isinstance(detail, dict) else None
    except (ValueError, AttributeError):
        return None


@login_required
@require_POST
@csrf_protect
def ask(request):
    try:
        body = json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError):
        return _error('Send JSON like {"message": "..."}.', 400)

    message = body.get("message") if isinstance(body, dict) else None
    if not isinstance(message, str) or not message.strip():
        return _error("Please type a message.", 400)
    if len(message) > MAX_MESSAGE_LENGTH:
        return _error(f"Please keep it under {MAX_MESSAGE_LENGTH} characters.", 400)
    return _forward(request, "POST", "/v1/chat", {"message": message.strip()})


@login_required
@require_http_methods(["GET", "DELETE"])
@csrf_protect
def history(request):
    """The user's own chat: read it, or clear it."""
    return _forward(request, request.method, "/v1/conversations/current")


@login_required
@require_POST
@csrf_protect
def voice(request):
    """One recorded question. Size is checked before the body is read; everything else
    (format, 30-second length, transcription, HR logic) is hr-assistant's job."""
    declared = request.META.get("CONTENT_LENGTH") or ""
    if declared.isdigit() and int(declared) > MAX_VOICE_BYTES:
        return _error(VOICE_ERRORS["too_large"][1], 413)
    audio = request.body
    if len(audio) > MAX_VOICE_BYTES:
        return _error(VOICE_ERRORS["too_large"][1], 413)
    if not audio:
        return _error("The recording was empty. Please try again.", 400)
    content_type = request.META.get("CONTENT_TYPE", "")
    return _forward(
        request,
        "POST",
        "/v1/voice",
        raw=audio,
        content_type=content_type,
        timeout=VOICE_TIMEOUT_SECONDS,
        errors=VOICE_ERRORS,
    )


# ---- actions with approvals (Phase 6): the panel's cards. hr-assistant binds every answer to
# the card's exact details and Horilla checks every write, so nothing here decides anything. ----

CARD_ANSWERS = ("yes", "no", "approve", "reject")


@login_required
@require_GET
def actions(request):
    """The signed-in user's open cards: their own, and a manager's for each team request."""
    return _forward(request, "GET", "/v1/actions/cards")


@login_required
@require_POST
@csrf_protect
def action_answer(request, thread):
    """Confirm, Cancel, Approve or Reject on one card. Only the card's id, its hash and the
    answer are passed on; who answers is the session user."""
    try:
        body = json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError):
        return _error("Send JSON like {\"card_id\": ..., \"hash\": ..., \"answer\": ...}.", 400)
    if not isinstance(body, dict):
        return _error("Send a JSON object.", 400)
    card_id, digest, answer = body.get("card_id"), body.get("hash"), body.get("answer")
    if answer not in CARD_ANSWERS or not isinstance(card_id, str) or not isinstance(digest, str):
        return _error("That is not an answer to a card.", 400)
    if len(card_id) > 64 or len(digest) > 64:
        return _error("That is not an answer to a card.", 400)
    payload = {"card_id": card_id, "hash": digest, "answer": answer}
    return _forward(request, "POST", f"/v1/actions/{thread}", payload)


# ---- policy documents: show the page and forward. hr-assistant asks Horilla's API for the
# permission on every call, so nothing here decides who may publish. ------------------------


def _policies(request, method, path, **kwargs):
    kwargs.setdefault("timeout", POLICY_TIMEOUT_SECONDS)
    return _forward(request, method, f"/v1/policies{path}", errors=POLICY_ERRORS, **kwargs)


def _can_publish(request):
    answer = _policies(request, "GET", "/access", timeout=TIMEOUT_SECONDS)
    try:
        return answer.status_code == 200 and json.loads(answer.content)["can_publish"] is True
    except (ValueError, KeyError, TypeError):
        return False


@login_required
@require_GET
def policies_access(request):
    """Whether to show the link in the AI panel."""
    return JsonResponse({"can_publish": _can_publish(request)})


@login_required
@require_GET
def policies_page(request):
    if not _can_publish(request):
        messages.error(request, "You don't have permission to manage policy documents.")
        return redirect("/")
    return render(request, "ai_assistant/policies.html")


@login_required
@require_http_methods(["GET", "POST"])
@csrf_protect
def policies_api(request):
    if request.method == "GET":
        return _policies(request, "GET", "")
    declared = request.META.get("CONTENT_LENGTH") or ""
    # A little room for the multipart wrapping; the file itself is checked below.
    if declared.isdigit() and int(declared) > MAX_POLICY_BYTES + 100_000:
        return _error(POLICY_ERRORS["too_large"][1], 413)
    upload = request.FILES.get("file")
    if upload is None:
        return _error("Please choose a file.", 400)
    if upload.size > MAX_POLICY_BYTES:
        return _error(POLICY_ERRORS["too_large"][1], 413)
    if not upload.size:
        return _error(POLICY_ERRORS["empty"][1], 400)
    return _policies(
        request,
        "POST",
        f"?filename={quote(upload.name[:200], safe='')}",
        raw=upload.read(),
        content_type="application/octet-stream",
    )


@login_required
@require_http_methods(["GET", "DELETE"])
@csrf_protect
def policy_api(request, document):
    return _policies(request, request.method, f"/{document}")


@login_required
@require_POST
@csrf_protect
def policy_action(request, document, action):
    if action not in POLICY_ACTIONS:
        return _error("Unknown action.", 404)
    details = None
    if action == "publish":
        try:
            details = json.loads(request.body or b"{}")
        except (ValueError, UnicodeDecodeError):
            return _error(POLICY_ERRORS["invalid_details"][1], 400)
    return _policies(request, "POST", f"/{document}/{action}", payload=details)
