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

import requests
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST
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

UNAVAILABLE = "The assistant is not available right now. Please try again in a minute."


def _error(message, status):
    return JsonResponse({"error": message}, status=status)


def _short_lived_token(user):
    token = AccessToken.for_user(user)
    token.set_exp(lifetime=TOKEN_LIFETIME)
    return str(token)


def _forward(
    request, method, path, payload=None, audio=None, content_type=None, timeout=TIMEOUT_SECONDS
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
    if audio is not None:
        # Raw bytes, as recorded; the bridge neither reads, converts nor keeps them.
        body = {"data": audio}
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
        if audio is not None:
            known = VOICE_ERRORS.get(_voice_error_code(response))
            if known:
                return _error(known[1], known[0])
        return _error(UNAVAILABLE, 502)
    try:
        return JsonResponse(response.json())
    except ValueError:
        logger.warning("AI assistant sent a reply that is not JSON")
        return _error(UNAVAILABLE, 502)


def _voice_error_code(response):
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
@require_GET
def history(request):
    return _forward(request, "GET", "/v1/conversations/current")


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
        audio=audio,
        content_type=content_type,
        timeout=VOICE_TIMEOUT_SECONDS,
    )
