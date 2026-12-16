"""Logout tells hr-assistant to forget the chat, and works whatever hr-assistant does."""

from unittest import mock

import requests
from django.test import Client, TestCase, override_settings
from rest_framework_simplejwt.tokens import AccessToken

from horilla.testkit.factories import make_company, make_employee

POST = "ai_assistant.signals.requests.post"


@override_settings(
    AI_ASSISTANT_URL="http://assistant.test", ASSISTANT_SHARED_SECRET="test-secret"
)
class LogoutTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        employee = make_employee(company=make_company(), email="out@test.horilla")
        cls.user = employee.employee_user_id
        cls.user.is_new_employee = False
        cls.user.save()

    def _log_out(self):
        client = Client()
        client.force_login(self.user)
        response = client.get("/logout/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", client.session)

    @mock.patch(POST, return_value=mock.Mock(status_code=200))
    def test_logout_forgets_the_chat_of_the_user_who_leaves(self, post):
        self._log_out()
        calls = {c.args[0]: c.kwargs for c in post.call_args_list}
        call = calls["http://assistant.test/v1/conversations/forget"]
        self.assertEqual(call["headers"]["X-Assistant-Secret"], "test-secret")
        token = AccessToken(call["headers"]["X-Horilla-Token"])
        self.assertEqual(str(token["user_id"]), str(self.user.id))
        self.assertLessEqual(call["timeout"], 2)

    def test_logout_works_when_the_assistant_is_down_or_failing(self):
        for problem in (requests.ConnectionError(), requests.Timeout(), ValueError()):
            with self.subTest(problem=problem), mock.patch(POST, side_effect=problem):
                self._log_out()
        with mock.patch(POST, return_value=mock.Mock(status_code=503)):
            self._log_out()

    @mock.patch(POST)
    def test_signed_out_visitor_and_missing_settings_call_nobody(self, post):
        self.assertEqual(Client().get("/logout/").status_code, 200)
        with override_settings(AI_ASSISTANT_URL=""):
            self._log_out()
        post.assert_not_called()
