"""Phase 7: the consent page of the MCP server and the end of MCP sign-ins at logout.

The MCP server is mocked: these tests check what the bridge does, not the server."""

from unittest import mock

from django.test import Client, TestCase, override_settings
from rest_framework_simplejwt.tokens import AccessToken

from horilla.testkit.factories import make_company, make_employee

GET = "ai_assistant.mcp_views.requests.get"
POST = "ai_assistant.mcp_views.requests.post"
LOGOUT_POST = "ai_assistant.signals.requests.post"
URL = "/ai-assistant/mcp/authorize/"
CSRF_TOKEN = "x" * 32
REQUEST = {
    "client_name": "Claude Code",
    "redirect_uri": "http://localhost:33418/callback",
    "scopes": ["hr.leave.read"],
    "resource": "http://localhost:8200/mcp",
}


def ok(data):
    return mock.Mock(status_code=200, json=mock.Mock(return_value=data))


@override_settings(
    AI_ASSISTANT_URL="http://assistant.test",
    AI_ASSISTANT_MCP_URL="http://mcp.test",
    ASSISTANT_SHARED_SECRET="test-secret",
)
class ConsentTests(TestCase):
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

    def _post(self, decision, request="req-1", csrf=True):
        headers = {"HTTP_X_CSRFTOKEN": CSRF_TOKEN} if csrf else {}
        return self.client.post(URL, {"request": request, "decision": decision}, **headers)

    @mock.patch(GET)
    def test_signed_out_visitor_goes_to_the_horilla_login_first(self, get):
        response = Client().get(URL + "?request=req-1")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response["Location"])
        self.assertIn("next=", response["Location"])
        get.assert_not_called()

    @mock.patch(GET, return_value=ok(REQUEST))
    def test_page_shows_the_app_what_it_may_read_and_where_the_answer_goes(self, get):
        response = self.client.get(URL + "?request=req-1")
        self.assertEqual(response.status_code, 200)
        page = response.content.decode()
        for text in ("Claude Code", "localhost:33418", "Authorise access", "Deny",
                     "your own leave balance"):
            self.assertIn(text, page)
        self.assertEqual(response["X-Frame-Options"], "DENY")
        (url,), call = get.call_args
        self.assertEqual(url, "http://mcp.test/oauth/bridge/request/req-1")
        self.assertEqual(call["headers"], {"X-Assistant-Secret": "test-secret"})

    @mock.patch(GET, return_value=mock.Mock(status_code=404))
    def test_an_expired_or_used_request_shows_a_plain_message(self, get):
        response = self.client.get(URL + "?request=old")
        self.assertEqual(response.status_code, 400)
        self.assertIn("expired", response.content.decode())

    @mock.patch(POST, return_value=ok({"redirect": "http://localhost:33418/callback?code=c&state=s"}))
    def test_authorise_hands_over_a_token_for_the_signed_in_person_only(self, post):
        response = self._post("allow")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "http://localhost:33418/callback?code=c&state=s")
        (url,), call = post.call_args
        self.assertEqual(url, "http://mcp.test/oauth/bridge/approve")
        self.assertEqual(call["json"]["decision"], "allow")
        token = AccessToken(call["json"]["horilla_token"])
        self.assertEqual(str(token["user_id"]), str(self.user.pk))
        self.assertLessEqual(token["exp"] - token["iat"], 12 * 60 * 60)

    @mock.patch(POST, return_value=ok({"redirect": "http://localhost:33418/callback?error=access_denied"}))
    def test_deny_sends_no_token(self, post):
        response = self._post("deny")
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("horilla_token", post.call_args.kwargs["json"])

    @mock.patch(GET, return_value=ok(REQUEST))
    @mock.patch(POST, return_value=ok({"redirect": "http://localhost:33418/callback?code=c&state=s"}))
    def test_a_real_browser_post_with_its_origin_passes_the_csrf_check(self, post, get):
        # Found live on 16 Dec 2026: with "Referrer-Policy: no-referrer" Chrome posted the form with
        # "Origin: null" and Django refused it (403). The page must keep the origin on its own post.
        page = self.client.get(URL + "?request=req-1")
        self.assertNotEqual(page["Referrer-Policy"], "no-referrer")
        response = self.client.post(
            URL, {"request": "req-1", "decision": "allow"},
            HTTP_X_CSRFTOKEN=CSRF_TOKEN, HTTP_ORIGIN="http://testserver",
        )
        self.assertEqual(response.status_code, 302)
        refused = self.client.post(
            URL, {"request": "req-1", "decision": "allow"},
            HTTP_X_CSRFTOKEN=CSRF_TOKEN, HTTP_ORIGIN="null",
        )
        self.assertEqual(refused.status_code, 403)  # what the browser did before the fix

    @mock.patch(POST)
    def test_the_buttons_need_the_csrf_token(self, post):
        response = self._post("allow", csrf=False)
        self.assertEqual(response.status_code, 403)
        post.assert_not_called()

    @mock.patch(POST, return_value=ok({"redirect": "javascript:alert(1)"}))
    def test_only_a_web_address_is_followed(self, post):
        self.assertEqual(self._post("allow").status_code, 400)

    @mock.patch(GET)
    def test_without_the_shared_secret_nothing_is_called(self, get):
        with override_settings(ASSISTANT_SHARED_SECRET=""):
            self.assertEqual(self.client.get(URL + "?request=req-1").status_code, 400)
        get.assert_not_called()


@override_settings(
    AI_ASSISTANT_URL="http://assistant.test",
    AI_ASSISTANT_MCP_URL="http://mcp.test",
    ASSISTANT_SHARED_SECRET="test-secret",
)
class LogoutEndsMcpTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        employee = make_employee(company=make_company(), email="leaver@test.horilla")
        cls.user = employee.employee_user_id
        cls.user.is_new_employee = False
        cls.user.save()

    @mock.patch(LOGOUT_POST, return_value=mock.Mock(status_code=200))
    def test_logout_ends_the_mcp_sign_ins_of_the_user_who_leaves(self, post):
        client = Client()
        client.force_login(self.user)
        self.assertEqual(client.get("/logout/").status_code, 200)
        calls = {c.args[0]: c.kwargs for c in post.call_args_list}
        call = calls["http://mcp.test/oauth/bridge/logout"]
        self.assertEqual(call["headers"], {"X-Assistant-Secret": "test-secret"})
        token = AccessToken(call["json"]["horilla_token"])
        self.assertEqual(str(token["user_id"]), str(self.user.id))


class FooterTests(TestCase):
    """Every signed-in page shows the MCP server's address in a one-line footer."""

    @classmethod
    def setUpTestData(cls):
        employee = make_employee(company=make_company(), email="footer@test.horilla")
        cls.user = employee.employee_user_id
        cls.user.is_new_employee = False
        cls.user.save()

    def _footer(self):
        client = Client()
        client.force_login(self.user)
        page = client.get("/", follow=True).content.decode()
        return page

    def test_the_footer_shows_the_default_address(self):
        page = self._footer()
        self.assertIn('class="ai-mcp-footer"', page)
        self.assertIn('href="http://localhost:8200/mcp"', page)

    @override_settings(AI_ASSISTANT_MCP_PUBLIC_URL="http://localhost:8201/mcp")
    def test_the_footer_follows_the_setting(self):
        self.assertIn('href="http://localhost:8201/mcp"', self._footer())

    def test_a_signed_out_visitor_sees_no_footer(self):
        self.assertNotIn("ai-mcp-footer", Client().get("/login/").content.decode())
