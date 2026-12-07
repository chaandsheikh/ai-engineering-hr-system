"""The voice bridge view: who may call it, the size limit, and what it forwards."""

from unittest import mock

import requests
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from rest_framework_simplejwt.tokens import AccessToken

from ai_assistant import views
from horilla.testkit.factories import make_company, make_employee

VOICE_URL = "/ai-assistant/voice/"
SECRET = "test-shared-secret"
CSRF_TOKEN = "a" * 32
CLIP = b"\x1a\x45\xdf\xa3" + b"\x00" * 2000  # WebM header + filler; never decoded here
WEBM = "audio/webm;codecs=opus"


def _reply(status=200, payload=None):
    response = mock.Mock(status_code=status)
    response.json.return_value = payload or {
        "outcome": "answered",
        "transcript": "How many annual leave days do I have left?",
        "reply": "You have 12 days of Annual Leave left.",
        "intent": "my_leave_balance",
    }
    return response


@override_settings(AI_ASSISTANT_URL="http://assistant.test", ASSISTANT_SHARED_SECRET=SECRET)
class VoiceViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        employee = make_employee(company=make_company(), email="voice@test.horilla")
        cls.user = employee.employee_user_id
        cls.user.is_new_employee = False
        cls.user.save()

    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)

    def _post(self, data=CLIP, signed_in=True, csrf=True, content_type=WEBM):
        if signed_in:
            self.client.force_login(self.user)
        headers = {}
        if csrf:
            self.client.cookies["csrftoken"] = CSRF_TOKEN
            headers["HTTP_X_CSRFTOKEN"] = CSRF_TOKEN
        return self.client.post(VOICE_URL, data=data, content_type=content_type, **headers)

    def test_url_name_resolves(self):
        self.assertEqual(reverse("ai-assistant-voice"), VOICE_URL)

    @mock.patch("ai_assistant.views.requests.request")
    def test_signed_out_request_is_rejected(self, request):
        response = self._post(signed_in=False)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response["Location"])
        request.assert_not_called()

    @mock.patch("ai_assistant.views.requests.request")
    def test_missing_csrf_token_is_rejected(self, request):
        response = self._post(csrf=False)
        self.assertEqual(response.status_code, 403)
        request.assert_not_called()

    @mock.patch("ai_assistant.views.requests.request")
    def test_oversize_audio_is_rejected_before_forwarding(self, request):
        response = self._post(data=b"\x1a\x45\xdf\xa3" + b"\x00" * views.MAX_VOICE_BYTES)
        self.assertEqual(response.status_code, 413)
        self.assertIn("too large", response.json()["error"])
        request.assert_not_called()

    @mock.patch("ai_assistant.views.requests.request")
    def test_empty_audio_is_rejected(self, request):
        response = self._post(data=b"")
        self.assertEqual(response.status_code, 400)
        request.assert_not_called()

    @mock.patch("ai_assistant.views.requests.request", return_value=_reply())
    def test_audio_secret_and_token_are_forwarded(self, request):
        response = self._post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["transcript"], "How many annual leave days do I have left?")

        request.assert_called_once()
        args, kwargs = request.call_args
        self.assertEqual(args[:2], ("POST", "http://assistant.test/v1/voice"))
        self.assertEqual(kwargs["data"], CLIP)
        self.assertNotIn("json", kwargs)
        self.assertEqual(kwargs["headers"]["Content-Type"], WEBM)
        self.assertEqual(kwargs["headers"]["X-Assistant-Secret"], SECRET)
        self.assertEqual(kwargs["timeout"], views.VOICE_TIMEOUT_SECONDS)
        token = AccessToken(kwargs["headers"]["X-Horilla-Token"])
        self.assertEqual(str(token["user_id"]), str(self.user.pk))
        self.assertEqual(token["exp"] - token["iat"], 5 * 60)
        self.assertNotIn(SECRET, response.content.decode())

    @mock.patch("ai_assistant.views.requests.request")
    def test_known_voice_refusals_reach_the_panel_with_bridge_wording(self, request):
        for code, status in (
            ("too_long", 413),
            ("unsupported_format", 415),
            ("transcription_unavailable", 503),
        ):
            request.return_value = _reply(
                status=status, payload={"detail": {"code": code, "message": "raw text"}}
            )
            response = self._post()
            self.assertEqual(response.status_code, status, code)
            self.assertEqual(response.json()["error"], views.VOICE_ERRORS[code][1])
            self.assertNotIn("raw text", response.content.decode())

    @mock.patch("ai_assistant.views.requests.request", return_value=_reply(status=401))
    def test_other_errors_are_not_passed_through(self, request):
        response = self._post()
        self.assertEqual(response.status_code, 502)

    @mock.patch("ai_assistant.views.requests.request", side_effect=requests.ConnectionError)
    def test_assistant_down_gives_the_unavailable_message(self, request):
        response = self._post()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"], views.UNAVAILABLE)

    @mock.patch("ai_assistant.views.requests.request")
    def test_get_is_not_allowed(self, request):
        self.client.force_login(self.user)
        self.assertNotEqual(self.client.get(VOICE_URL).status_code, 200)
        request.assert_not_called()
