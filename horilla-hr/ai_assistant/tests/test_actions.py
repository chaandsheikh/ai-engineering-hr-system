"""The panel's cards (Phase 6): the bridge forwards the card's id, its hash and the answer, as the
session user, and nothing else. It decides nothing: hr-assistant and Horilla do."""

import json
from unittest import mock

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from rest_framework_simplejwt.tokens import AccessToken

from horilla.testkit.factories import make_company, make_employee

SECRET = "test-shared-secret"
CSRF_TOKEN = "a" * 32
THREAD = "6f1f8c3e-2b7a-4d3e-9a51-0c1d2e3f4a5b"
CARD = {"card_id": "1c9e7a52-0d4b-4a6f-8c3e-2b7a4d3e9a51", "hash": "ab" * 32, "answer": "yes"}


def _reply(payload):
    response = mock.Mock(status_code=200)
    response.json.return_value = payload
    return response


@override_settings(AI_ASSISTANT_URL="http://assistant.test", ASSISTANT_SHARED_SECRET=SECRET)
class ActionViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        employee = make_employee(company=make_company(), email="cards@test.horilla")
        cls.user = employee.employee_user_id
        cls.user.is_new_employee = False
        cls.user.save()

    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)

    def _post(self, body, csrf=True, thread=THREAD):
        self.client.force_login(self.user)
        headers = {}
        if csrf:
            self.client.cookies["csrftoken"] = CSRF_TOKEN
            headers["HTTP_X_CSRFTOKEN"] = CSRF_TOKEN
        return self.client.post(
            f"/ai-assistant/actions/{thread}/",
            data=json.dumps(body),
            content_type="application/json",
            **headers,
        )

    def test_url_names_resolve(self):
        self.assertEqual(reverse("ai-assistant-actions"), "/ai-assistant/actions/")
        self.assertEqual(
            reverse("ai-assistant-action-answer", args=[THREAD]),
            f"/ai-assistant/actions/{THREAD}/",
        )

    @mock.patch("ai_assistant.views.requests.request", return_value=_reply({"cards": []}))
    def test_open_cards_are_asked_for_as_the_session_user(self, call):
        self.client.force_login(self.user)
        response = self.client.get("/ai-assistant/actions/")
        self.assertEqual(response.status_code, 200)
        args, kwargs = call.call_args
        self.assertEqual(args[:2], ("GET", "http://assistant.test/v1/actions/cards"))
        token = AccessToken(kwargs["headers"]["X-Horilla-Token"])
        self.assertEqual(str(token["user_id"]), str(self.user.pk))

    @mock.patch("ai_assistant.views.requests.request")
    def test_signed_out_gets_no_cards_and_cannot_answer(self, call):
        self.assertEqual(self.client.get("/ai-assistant/actions/").status_code, 302)
        self.client.cookies["csrftoken"] = CSRF_TOKEN
        response = self.client.post(
            f"/ai-assistant/actions/{THREAD}/",
            data=json.dumps(CARD),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=CSRF_TOKEN,
        )
        self.assertEqual(response.status_code, 302)
        call.assert_not_called()

    @mock.patch(
        "ai_assistant.views.requests.request",
        return_value=_reply({"reply": "Sent.", "outcome": "sent", "card": None}),
    )
    def test_an_answer_forwards_only_the_card_its_hash_and_the_answer(self, call):
        forged = CARD | {"employee_id": 1, "by": 1, "role": "admin", "args": {"days": 99}}
        response = self._post(forged)
        self.assertEqual(response.status_code, 200)
        args, kwargs = call.call_args
        self.assertEqual(args[:2], ("POST", f"http://assistant.test/v1/actions/{THREAD}"))
        self.assertEqual(kwargs["json"], CARD)

    @mock.patch("ai_assistant.views.requests.request")
    def test_an_answer_needs_the_csrf_token(self, call):
        self.assertEqual(self._post(CARD, csrf=False).status_code, 403)
        call.assert_not_called()

    @mock.patch("ai_assistant.views.requests.request")
    def test_anything_but_an_answer_is_refused_here(self, call):
        for body in (
            CARD | {"answer": "approve_all"},
            CARD | {"answer": None},
            CARD | {"hash": "x" * 500},
            CARD | {"card_id": 7},
            ["yes"],
        ):
            self.assertEqual(self._post(body).status_code, 400, body)
        self.assertEqual(self._post(CARD, thread="not-a-uuid").status_code, 404)
        call.assert_not_called()

    @mock.patch("ai_assistant.views.requests.request")
    def test_get_cannot_answer_a_card(self, call):
        self.client.force_login(self.user)
        response = self.client.get(f"/ai-assistant/actions/{THREAD}/")
        self.assertEqual(response.status_code, 405)
        call.assert_not_called()
