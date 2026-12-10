"""The AI button's bridge view: who may call it, and what it forwards."""

import json
from unittest import mock

import requests
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from rest_framework_simplejwt.tokens import AccessToken

from horilla.testkit.factories import make_company, make_employee

ASK_URL = "/ai-assistant/ask/"
SECRET = "test-shared-secret"
CSRF_TOKEN = "a" * 32  # Django accepts a 32-character secret in cookie and header


def _reply(status=200, payload=None):
    response = mock.Mock(status_code=status)
    response.json.return_value = payload or {"reply": "Hello", "intent": "unknown"}
    return response


@override_settings(
    AI_ASSISTANT_URL="http://assistant.test", ASSISTANT_SHARED_SECRET=SECRET
)
class AskViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        company = make_company()
        cls.employee = make_employee(company=company, email="ai@test.horilla")
        cls.user = cls.employee.employee_user_id
        cls.user.set_password("pass")
        # Past the first-login password change (ForcePasswordChangeMiddleware).
        cls.user.is_new_employee = False
        cls.user.save()

    def setUp(self):
        # enforce_csrf_checks: the default test client skips CSRF entirely.
        self.client = Client(enforce_csrf_checks=True)

    def _signed_in_post(self, body, csrf=True):
        self.client.force_login(self.user)
        headers = {}
        if csrf:
            # What the page does: the csrftoken cookie plus the same value in
            # the X-CSRFToken header (index.html hands it to the widget).
            self.client.cookies["csrftoken"] = CSRF_TOKEN
            headers["HTTP_X_CSRFTOKEN"] = CSRF_TOKEN
        return self.client.post(
            ASK_URL, data=json.dumps(body), content_type="application/json", **headers
        )

    def test_url_name_resolves(self):
        self.assertEqual(reverse("ai-assistant-ask"), ASK_URL)

    @mock.patch("ai_assistant.views.requests.request")
    def test_signed_out_request_is_rejected(self, post):
        # A valid CSRF token, so it is login_required that turns this away.
        self.client.cookies["csrftoken"] = CSRF_TOKEN
        response = self.client.post(
            ASK_URL,
            data=json.dumps({"message": "hi"}),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=CSRF_TOKEN,
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response["Location"])
        post.assert_not_called()

    @mock.patch("ai_assistant.views.requests.request")
    def test_missing_csrf_token_is_rejected(self, post):
        response = self._signed_in_post({"message": "hi"}, csrf=False)
        self.assertEqual(response.status_code, 403)
        post.assert_not_called()

    @mock.patch("ai_assistant.views.requests.request", return_value=_reply())
    def test_token_and_secret_are_forwarded(self, post):
        response = self._signed_in_post({"message": "  How many leave days?  "})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"reply": "Hello", "intent": "unknown"})

        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args[:2], ("POST", "http://assistant.test/v1/chat"))
        self.assertEqual(kwargs["json"], {"message": "How many leave days?"})
        self.assertEqual(kwargs["timeout"], 10)
        self.assertEqual(kwargs["headers"]["X-Assistant-Secret"], SECRET)

        token = AccessToken(kwargs["headers"]["X-Horilla-Token"])
        self.assertEqual(str(token["user_id"]), str(self.user.pk))
        lifetime = token["exp"] - token["iat"]
        self.assertEqual(lifetime, 5 * 60)

    @mock.patch("ai_assistant.views.requests.request", side_effect=requests.Timeout)
    def test_slow_assistant_gives_a_friendly_error(self, post):
        response = self._signed_in_post({"message": "hi"})
        self.assertEqual(response.status_code, 504)
        self.assertIn("too long", response.json()["error"])

    @mock.patch(
        "ai_assistant.views.requests.request", side_effect=requests.ConnectionError
    )
    def test_assistant_down_gives_a_friendly_error(self, post):
        response = self._signed_in_post({"message": "hi"})
        self.assertEqual(response.status_code, 503)
        self.assertIn("not available", response.json()["error"])
        self.assertNotIn(SECRET, response.content.decode())

    @mock.patch("ai_assistant.views.requests.request", return_value=_reply(status=401))
    def test_assistant_error_status_is_not_passed_through(self, post):
        response = self._signed_in_post({"message": "hi"})
        self.assertEqual(response.status_code, 502)
        self.assertIn("error", response.json())

    @mock.patch("ai_assistant.views.requests.request")
    def test_empty_message_is_rejected(self, post):
        response = self._signed_in_post({"message": "   "})
        self.assertEqual(response.status_code, 400)
        post.assert_not_called()

    @mock.patch("ai_assistant.views.requests.request")
    def test_get_is_not_allowed(self, post):
        self.client.force_login(self.user)
        response = self.client.get(ASK_URL)
        self.assertNotEqual(response.status_code, 200)
        post.assert_not_called()

    @override_settings(ASSISTANT_SHARED_SECRET="")
    @mock.patch("ai_assistant.views.requests.request")
    def test_unconfigured_secret_does_not_call_out(self, post):
        response = self._signed_in_post({"message": "hi"})
        self.assertEqual(response.status_code, 503)
        post.assert_not_called()


@override_settings(ASSISTANT_SHARED_SECRET=SECRET)
class HistoryViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        employee = make_employee(company=make_company(), email="h@test.horilla")
        cls.user = employee.employee_user_id
        cls.user.is_new_employee = False
        cls.user.save()

    @override_settings(AI_ASSISTANT_URL="http://assistant.test", ASSISTANT_SHARED_SECRET=SECRET)
    @mock.patch(
        "ai_assistant.views.requests.request",
        return_value=_reply(payload={"conversation_id": None, "messages": []}),
    )
    def test_history_is_forwarded_for_the_session_user(self, request):
        self.client.force_login(self.user)
        response = self.client.get("/ai-assistant/history/")
        self.assertEqual(response.status_code, 200)
        args, kwargs = request.call_args
        self.assertEqual(args[:2], ("GET", "http://assistant.test/v1/conversations/current"))
        token = AccessToken(kwargs["headers"]["X-Horilla-Token"])
        self.assertEqual(str(token["user_id"]), str(self.user.pk))
        self.assertNotIn("X-Horilla-Token", response.content.decode())

    @override_settings(AI_ASSISTANT_URL="http://assistant.test", ASSISTANT_SHARED_SECRET=SECRET)
    @mock.patch(
        "ai_assistant.views.requests.request",
        return_value=_reply(payload={"cleared": True}),
    )
    def test_clear_needs_a_csrf_token_and_is_forwarded(self, request):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        self.assertEqual(client.delete("/ai-assistant/history/").status_code, 403)
        request.assert_not_called()
        client.cookies["csrftoken"] = CSRF_TOKEN
        response = client.delete("/ai-assistant/history/", HTTP_X_CSRFTOKEN=CSRF_TOKEN)
        self.assertEqual(response.json(), {"cleared": True})
        args, _kwargs = request.call_args
        self.assertEqual(args[:2], ("DELETE", "http://assistant.test/v1/conversations/current"))

    @mock.patch("ai_assistant.views.requests.request")
    def test_history_needs_a_session(self, request):
        response = self.client.get("/ai-assistant/history/")
        self.assertEqual(response.status_code, 302)
        request.assert_not_called()


class WidgetIncludedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        employee = make_employee(company=make_company(), email="w@test.horilla")
        cls.user = employee.employee_user_id
        cls.user.is_new_employee = False
        cls.user.save()

    def test_signed_in_page_has_the_ai_button(self):
        self.client.force_login(self.user)
        response = self.client.get("/employee/employee-profile/")
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertEqual(html.count('id="ai-assistant"'), 1)
        self.assertIn('data-ask-url="/ai-assistant/ask/"', html)
        self.assertIn("ai_assistant/assistant.js", html)
        self.assertRegex(html, r'data-csrf="[A-Za-z0-9]{32,}"')
        self.assertNotIn(SECRET, html)

    def test_login_page_has_no_ai_button(self):
        response = self.client.get("/login/")
        self.assertNotIn('id="ai-assistant"', response.content.decode())


class DemoAccountsTests(TestCase):
    @override_settings(DEBUG=True, DEMO_PASSWORD="demo-pass")
    def test_the_login_page_lists_them_in_a_demo(self):
        self.assertContains(self.client.get("/login/"), "demo-pass")

    def test_and_never_otherwise(self):
        for debug, password in ((False, "demo-pass"), (True, "")):
            with override_settings(DEBUG=debug, DEMO_PASSWORD=password):
                body = self.client.get("/login/").content.decode()
                self.assertNotIn("demo-pass", body)
                self.assertNotIn("maya@northwind.example", body)
