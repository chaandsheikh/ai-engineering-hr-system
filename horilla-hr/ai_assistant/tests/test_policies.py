"""The policy document views: who may call them, the size limit, and what they forward. Who may
publish is decided by hr-assistant (from Horilla's API); these tests only check that the bridge
asks it and adds nothing of its own."""

import json
import uuid
from unittest import mock

import requests
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from rest_framework_simplejwt.tokens import AccessToken

from ai_assistant import views
from horilla.testkit.factories import make_company, make_employee

SECRET = "test-shared-secret"
CSRF_TOKEN = "a" * 32
API = "/ai-assistant/policies/api/"
DOC = f"{API}{uuid.uuid4()}/"


def _reply(status=200, payload=None):
    response = mock.Mock(status_code=status)
    response.json.return_value = payload if payload is not None else {"can_publish": True}
    return response


@mock.patch("ai_assistant.views.requests.request", return_value=_reply())
@override_settings(AI_ASSISTANT_URL="http://assistant.test", ASSISTANT_SHARED_SECRET=SECRET)
class PolicyViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        employee = make_employee(company=make_company(), email="policy@test.horilla")
        cls.user = employee.employee_user_id
        cls.user.is_new_employee = False
        cls.user.save()

    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)

    def _call(self, method, url, signed_in=True, csrf=True, **kwargs):
        if signed_in:
            self.client.force_login(self.user)
        if csrf:
            self.client.cookies["csrftoken"] = CSRF_TOKEN
            kwargs["HTTP_X_CSRFTOKEN"] = CSRF_TOKEN
        return getattr(self.client, method)(url, **kwargs)

    def _upload(self, data=b"# Policy", name="h & b.md", **kwargs):
        file = SimpleUploadedFile(name, data)
        return self._call("post", API, data={"file": file}, **kwargs)

    def test_signed_out_is_rejected_everywhere(self, request):
        for method, url in (
            ("get", "/ai-assistant/policies/"),
            ("get", "/ai-assistant/policies/access/"),
            ("get", API),
            ("delete", DOC),
            ("post", f"{DOC}publish/"),
        ):
            response = self._call(method, url, signed_in=False)
            self.assertEqual(response.status_code, 302, url)
            self.assertIn("/login", response["Location"])
        self.assertEqual(self._upload(signed_in=False).status_code, 302)
        request.assert_not_called()

    def test_every_change_needs_a_csrf_token(self, request):
        self.assertEqual(self._upload(csrf=False).status_code, 403)
        for method, url in (("delete", DOC), ("post", f"{DOC}withdraw/")):
            self.assertEqual(self._call(method, url, csrf=False).status_code, 403)
        request.assert_not_called()

    def test_the_page_opens_only_for_a_clear_yes(self, request):
        page = "/ai-assistant/policies/"
        self.assertContains(self._call("get", page), "Policy documents")
        for answer in (
            _reply(payload={"can_publish": False}),
            _reply(payload={"can_publish": "true"}),
            _reply(payload={}),
            _reply(payload=[]),
            _reply(status=500),
        ):
            request.return_value = answer
            self.assertRedirects(self._call("get", page), "/", fetch_redirect_response=False)
        request.side_effect = requests.ConnectionError
        self.assertRedirects(self._call("get", page), "/", fetch_redirect_response=False)

    def test_the_file_is_forwarded_as_the_session_user(self, request):
        self._upload(b"# Policy")
        args, kwargs = request.call_args
        url = "http://assistant.test/v1/policies?filename=h%20%26%20b.md"
        self.assertEqual(args[:2], ("POST", url))
        self.assertEqual(kwargs["data"], b"# Policy")
        self.assertEqual(kwargs["headers"]["X-Assistant-Secret"], SECRET)
        token = AccessToken(kwargs["headers"]["X-Horilla-Token"])
        self.assertEqual(str(token["user_id"]), str(self.user.pk))

    def test_a_large_or_empty_or_missing_file_goes_no_further(self, request):
        big = b"x" * (views.MAX_POLICY_BYTES + 1)
        self.assertEqual(self._upload(big).status_code, 413)
        self.assertEqual(self._upload(b"").status_code, 400)
        self.assertEqual(self._call("post", API).status_code, 400)
        request.assert_not_called()

    def test_refusals_get_the_bridges_own_words(self, request):
        for code, (status, words) in views.POLICY_ERRORS.items():
            detail = {"code": code, "message": "internal detail"}
            request.return_value = _reply(status, {"detail": detail})
            response = self._upload()
            self.assertEqual(response.status_code, status)
            self.assertEqual(response.json(), {"error": words})

    def test_other_errors_are_not_passed_through(self, request):
        request.return_value = _reply(500, {"detail": "stack trace"})
        response = self._upload()
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("stack", response.content.decode())

    def test_actions_are_forwarded_and_unknown_ones_are_not(self, request):
        details = {"version": "3.0"}
        self._call(
            "post",
            f"{DOC}publish/",
            data=json.dumps(details),
            content_type="application/json",
        )
        self.assertTrue(request.call_args.args[1].endswith("/publish"))
        self.assertEqual(request.call_args.kwargs["json"], details)
        self._call("post", f"{DOC}withdraw/")
        self.assertTrue(request.call_args.args[1].endswith("/withdraw"))
        self._call("delete", DOC)
        self.assertEqual(request.call_args.args[0], "DELETE")
        before = request.call_count
        self.assertEqual(self._call("post", f"{DOC}chown/").status_code, 404)
        self.assertEqual(self._call("get", f"{API}../../chat/").status_code, 404)
        self.assertEqual(request.call_count, before)
