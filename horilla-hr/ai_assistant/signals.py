"""At logout, hr-assistant forgets what it remembered of that user's chat.

Hangs on Django's own logout signal, so Horilla's logout code is unchanged. Nothing here may
stop or noticeably delay a logout: one short call, and any problem only leaves a log line.
hr-assistant forgets a quiet chat by itself anyway."""

import logging

import requests
from django.conf import settings
from django.contrib.auth.signals import user_logged_out
from django.dispatch import receiver

from ai_assistant.views import _short_lived_token

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 2


@receiver(user_logged_out, dispatch_uid="ai_assistant_forget_chat")
def forget_chat(sender, request=None, user=None, **kwargs):
    try:
        base_url = getattr(settings, "AI_ASSISTANT_URL", "").rstrip("/")
        secret = getattr(settings, "ASSISTANT_SHARED_SECRET", "")
        if user is None or not base_url or not secret:
            return
        response = requests.post(
            f"{base_url}/v1/conversations/forget",
            headers={
                "X-Assistant-Secret": secret,
                "X-Horilla-Token": _short_lived_token(user),
            },
            timeout=TIMEOUT_SECONDS,
        )
        if response.status_code != 200:
            logger.warning(
                "AI chat not forgotten at logout: HTTP %s", response.status_code
            )
    except Exception as exc:  # whatever it is, the user is logging out
        logger.warning("AI chat not forgotten at logout: %s", type(exc).__name__)
