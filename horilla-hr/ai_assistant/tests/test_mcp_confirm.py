"""Phase 7.2: the confirm page of request_leave. hr-assistant is mocked: these tests check what
the bridge does. The card's rules (owner, hash, expiry, used, exactly once) are hr-assistant's
and are tested there, on the real graph.

The page reads the card with the signed-in person's own token and shows it only if hr-assistant
says it is theirs, it is the card in the link and it is still open. Confirm or Cancel go to the
panel's own press route, with the card's id and hash as hr-assistant gave them."""

from unittest import mock

from django.test import Client, TestCase, override_settings
from rest_framework_simplejwt.tokens import AccessToken

from horilla.testkit.factories import make_company, make_employee

CALL = "ai_assistant.mcp_views.requests.request"
THREAD = "8a3f0c2e-0000-4000-8000-000000000001"
CARD_ID = "8a3f0c2e-0000-4000-8000-000000000002"
URL = f"/ai-assistant/mcp/confirm/{THREAD}/?card={CARD_ID}"
CSRF_TOKEN = "x" * 32
CARD = {
    "thread_id": THREAD,
    "card_id": CARD_ID,
    "hash": "a" * 64,
    "kind": "request",
    "title": "Leave request",
    "lines": [
        ["Who", "Maya Collins"],
        ["Leave type", "Annual Leave"],
        ["Dates", "Mon 21 Dec 2026 to Tue 22 Dec 2026"],
        ["Working days", "2"],
        ["Balance", "12 → 10"],
    ],
    "expires_at": "2026-12-14T09:10:00+00:00",
}


def answer(status=200, data=None):
    return mock.Mock(status_code=status, json=mock.Mock(return_value=data or {}))


OPEN = answer(data={"card": CARD, "status": "open", "open": True})
SENT = answer(data={"reply": "Sent to Horilla: it is waiting for Jordan.", "outcome": "sent"})


@override_settings(AI_ASSISTANT_URL="http://assistant.test", ASSISTANT_SHARED_SECRET="test-secret")
class ConfirmPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        employee = make_employee(company=make_company(), email="maya@test.horilla")
        cls.user = employee.employee_user_id
        cls.user.is_new_employee = False
        cls.user.save()

    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.user)
        self.client.cookies["csrftoken"] = CSRF_TOKEN

    def _post(self, decision, url=URL, csrf=True):
        headers = {"HTTP_X_CSRFTOKEN": CSRF_TOKEN} if csrf else {}
        return self.client.post(url, {"decision": decision}, **headers)

    @mock.patch(CALL)
    def test_a_signed_out_visitor_goes_to_the_horilla_login_first(self, call):
        response = Client().get(URL)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response["Location"])
        call.assert_not_called()

    @mock.patch(CALL, return_value=OPEN)
    def test_the_owner_sees_the_card_with_confirm_and_cancel(self, call):
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 200)
        page = response.content.decode()
        for text in ("Annual Leave", "Mon 21 Dec 2026 to Tue 22 Dec 2026", "12 → 10",
                     "Confirm", "Cancel", "Nothing has been sent"):
            self.assertIn(text, page)
        self.assertNotIn("a" * 64, page)  # the hash stays between the bridge and hr-assistant
        self.assertEqual(response["X-Frame-Options"], "DENY")
        self.assertIn("no-store", response["Cache-Control"])
        (method, url), kwargs = call.call_args
        self.assertEqual((method, url), ("GET", f"http://assistant.test/v1/actions/{THREAD}"))
        token = AccessToken(kwargs["headers"]["X-Horilla-Token"])
        self.assertEqual(str(token["user_id"]), str(self.user.pk))  # the visitor's own token

    @mock.patch(CALL, return_value=answer(403))
    def test_anyone_else_is_refused_and_sees_no_card(self, call):
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 403)
        page = response.content.decode()
        self.assertIn("belongs to someone else", page)
        self.assertNotIn("Annual Leave", page)
        self.assertNotIn('name="decision"', page)

    @mock.patch(CALL)
    def test_a_card_that_changed_expired_or_was_used_is_refused_without_buttons(self, call):
        for label, found in (
            ("changed", answer(data={"card": CARD | {"card_id": "other"}, "open": True})),
            ("expired", answer(data={"card": CARD, "status": "open", "open": False})),
            ("used", answer(data={"card": CARD, "status": "waiting", "open": False})),
            ("unknown", answer(404)),
        ):
            call.reset_mock(return_value=True)
            call.return_value = found
            response = self.client.get(URL)
            self.assertEqual(response.status_code, 410 if label != "unknown" else 404, label)
            page = response.content.decode()
            self.assertIn("Nothing more was sent", page, label)
            self.assertNotIn('name="decision"', page, label)

    @mock.patch(CALL, side_effect=[OPEN, SENT])
    def test_confirm_sends_the_cards_own_id_and_hash_to_the_panels_press_route(self, call):
        response = self._post("confirm")
        self.assertEqual(response.status_code, 200)
        self.assertIn("waiting for Jordan", response.content.decode())
        (method, url), kwargs = call.call_args
        self.assertEqual((method, url), ("POST", f"http://assistant.test/v1/actions/{THREAD}"))
        self.assertEqual(kwargs["json"], {"card_id": CARD_ID, "hash": "a" * 64, "answer": "yes"})

    @mock.patch(CALL, side_effect=[OPEN, answer(data={"reply": "OK, nothing was sent.",
                                                       "outcome": "declined"})])  # fmt: skip
    def test_cancel_says_no(self, call):
        response = self._post("cancel")
        self.assertIn("nothing was sent", response.content.decode())
        self.assertEqual(call.call_args.kwargs["json"]["answer"], "no")

    @mock.patch(CALL, return_value=answer(data={"card": CARD, "status": "waiting", "open": False}))
    def test_a_second_click_or_reload_after_sending_sends_nothing(self, call):
        response = self._post("confirm")
        self.assertEqual(response.status_code, 410)
        self.assertEqual([c.args[0] for c in call.call_args_list], ["GET"])

    @mock.patch(CALL, return_value=answer(data={"card": CARD, "status": "sending", "open": False,
                                                 "retry": True}))  # fmt: skip
    def test_a_send_whose_answer_was_lost_offers_check_again_and_never_cancel(self, call):
        # Review, 7.2: Horilla timed out on the write; a reload must not say "already used".
        page = self.client.get(URL)
        self.assertEqual(page.status_code, 200)
        self.assertIn('data-outcome="retry"', page.content.decode())
        self.assertIn("Check again", page.content.decode())
        self.assertNotIn('value="cancel"', page.content.decode())
        call.side_effect = [call.return_value, SENT]
        self.assertIn("waiting for Jordan", self._post("cancel").content.decode())
        self.assertEqual(call.call_args.kwargs["json"]["answer"], "yes")  # only ever a check

    @mock.patch(CALL)
    def test_the_buttons_need_the_csrf_token(self, call):
        self.assertEqual(self._post("confirm", csrf=False).status_code, 403)
        call.assert_not_called()

    @mock.patch(CALL, return_value=OPEN)
    def test_a_link_without_its_card_id_is_refused(self, call):
        response = self.client.get(f"/ai-assistant/mcp/confirm/{THREAD}/")
        self.assertEqual(response.status_code, 410)

    @mock.patch(CALL, side_effect=__import__("requests").ConnectionError())
    def test_when_the_assistant_is_down_nothing_is_sent_and_the_page_says_so(self, call):
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 503)
        self.assertIn("not available", response.content.decode())

    @mock.patch(CALL)
    def test_without_the_shared_secret_nothing_is_called(self, call):
        with override_settings(ASSISTANT_SHARED_SECRET=""):
            self.assertEqual(self.client.get(URL).status_code, 503)
        call.assert_not_called()


@override_settings(AI_ASSISTANT_URL="http://assistant.test", AI_ASSISTANT_MCP_URL="http://mcp.test",
                   ASSISTANT_SHARED_SECRET="test-secret")  # fmt: skip
class ConsentScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        employee = make_employee(company=make_company(), email="maya@test.horilla")
        cls.user = employee.employee_user_id
        cls.user.is_new_employee = False
        cls.user.save()

    def _page(self, scopes):
        data = {"client_name": "ChatGPT", "redirect_uri": "https://chatgpt.com/cb", "scopes": scopes}
        self.client.force_login(self.user)
        with mock.patch("ai_assistant.mcp_views.requests.get", return_value=answer(data=data)):
            return self.client.get("/ai-assistant/mcp/authorize/?request=r").content.decode()

    def test_the_consent_page_names_leave_requests_only_when_they_are_asked_for(self):
        both = self._page(["hr.leave.read", "hr.leave.request"])
        self.assertIn("Prepare leave requests for you", both)
        self.assertIn("nothing is sent until you click Confirm", both)
        read = self._page(["hr.leave.read"])
        self.assertNotIn("Prepare leave requests", read)
        self.assertIn("Read-only", read)
