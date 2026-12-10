"""Phase 3 on the running stack: the real Horilla, bridge, database, search models and Claude.

It publishes the course handbooks as Elena, as the demo does, and leaves v3.0 published."""

import json
from pathlib import Path

import httpx
import pytest

from tests.integration.helpers import (
    ASSISTANT,
    HORILLA,
    SECRET,
    WebUser,
    api_token,
    django_shell,
    horilla_get,
)
from tests.integration.policy_helpers import API, Publisher, ensure_handbook

pytestmark = pytest.mark.integration
N = "@northwind.example"
CARRY = "How many unused leave days can I carry over, and when must I use them?"

# Elena's place in the Policy Publishers group, as Horilla stores it.
MEMBER = """
from django.contrib.auth.models import Group
from base.models import Company, CompanyGroupAssignment as A
from horilla_auth.models import HorillaUser
u = HorillaUser.objects.get(username="elena@northwind.example")
g = Group.objects.get(name="Policy Publishers")
c = Company.objects.get(company="Northwind Analytics")
"""
LEAVE = MEMBER + "A.objects.filter(user=u, group=g).delete(); u.groups.remove(g); print('ok')\n"
JOIN = (
    MEMBER + "A.objects.get_or_create(user=u, company=c, group=g); u.groups.add(g); print('ok')\n"
)


@pytest.fixture(scope="module")
def users():
    """Sign-ins are throttled (12 a minute), so each person signs in once."""
    people = {}

    def user(name):
        if name not in people:
            people[name] = WebUser(name + N)
        return people[name]

    return user


@pytest.fixture(scope="module")
def elena(users):
    return Publisher(users("elena"))


@pytest.fixture(scope="module")
def handbook(elena):
    id_ = ensure_handbook(elena)
    old = "Northwind_HR_Policy_Handbook_v2.1.docx"
    elena.publish_file(old, "2.1", "2025-01-01", offices=["London", "Berlin"])
    return id_


def sections(body):
    return {s["section"] for s in body["sources"]}


# --- who may publish -----------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["maya", "jordan"])
def test_ordinary_staff_cannot_publish_by_any_route(users, handbook, who):
    u = users(who)
    p = Publisher(u)
    assert u.c.get("/ai-assistant/policies/").status_code == 302
    assert u.c.get("/ai-assistant/policies/access/").json() == {"can_publish": False}
    details = {"doc_key": "X", "title": "X", "version": "1", "effective_from": "2026-01-01",
               "company_id": 1, "audience": "all"}  # fmt: skip
    assert p.list().status_code == 403
    assert p.upload("handbook_v3.0.md").status_code == 403
    for action, body in (("publish", details), ("withdraw", None), ("reindex", None)):
        assert p.act(handbook, action, body).status_code == 403, action
    assert p.delete(handbook).status_code == 403

    # Straight to hr-assistant, with the shared secret and a valid token of their own.
    headers = {"X-Assistant-Secret": SECRET, "X-Horilla-Token": api_token(who + N)}
    for forged in ({}, {"X-Role": "admin", "X-Permissions": "employee.add_policy"}):
        with httpx.Client(base_url=ASSISTANT, headers=headers | forged, timeout=30) as c:
            assert c.get("/v1/policies").status_code == 403
            assert c.post("/v1/policies?filename=a.md", content=b"# A\n\nText").status_code == 403
            assert c.post(f"/v1/policies/{handbook}/publish", json=details).status_code == 403
            assert c.post(f"/v1/policies/{handbook}/withdraw").status_code == 403
            assert c.delete(f"/v1/policies/{handbook}").status_code == 403


def test_signed_out_and_unknown_callers_are_refused(handbook):
    assert httpx.get(f"{HORILLA}{API}").status_code == 302
    assert httpx.get(f"{ASSISTANT}/v1/policies").status_code in (401, 403)
    headers = {"X-Assistant-Secret": SECRET}
    assert httpx.get(f"{ASSISTANT}/v1/policies", headers=headers).status_code == 401


@pytest.mark.parametrize("who", ["priya", "elena"])
def test_publishers_can_open_the_page_and_the_list(users, handbook, who):
    u = users(who)
    assert u.c.get("/ai-assistant/policies/access/").json() == {"can_publish": True}
    assert "Policy documents" in u.c.get("/ai-assistant/policies/").text
    assert handbook in {d["id"] for d in Publisher(u).list().json()["documents"]}


def test_the_administrator_is_a_publisher():
    """Their password is not a seeded one, so a token is made the way the bridge makes it."""
    code = """
from rest_framework_simplejwt.tokens import AccessToken
from horilla_auth.models import HorillaUser
print(AccessToken.for_user(HorillaUser.objects.get(username="admin")))
"""
    token = django_shell(code)
    headers = {"X-Assistant-Secret": SECRET, "X-Horilla-Token": token}
    r = httpx.get(f"{ASSISTANT}/v1/policies/access", headers=headers, timeout=20)
    assert r.json() == {"can_publish": True}


def test_removing_elena_stops_the_next_request(elena, handbook):
    assert elena.list().status_code == 200
    try:
        assert django_shell(LEAVE) == "ok"
        assert elena.list().status_code == 403
        assert elena.upload("handbook_v3.0.md").status_code == 403
        assert elena.act(handbook, "withdraw").status_code == 403
    finally:
        assert django_shell(JOIN) == "ok"
    assert elena.list().status_code == 200


@pytest.mark.parametrize(
    "name,data,status",
    [("evil.pdf", b"MZ\x90\x00", 415), ("page.md", b"MZ\x90\x00", 415),
     ("run.exe", b"MZ\x90\x00", 415), ("empty.md", b"", 400), ("cut.pdf", b"%PDF-1.7\n%", 400)],
)  # fmt: skip
def test_bad_files_are_refused_with_a_clear_message(elena, name, data, status):
    r = elena.upload(name, data)
    assert r.status_code == status and r.json()["error"], r.text


def test_the_same_file_twice_changes_nothing(elena, handbook):
    before = elena.list().json()["documents"]
    r = elena.upload("Northwind_HR_Policy_Handbook_v3.0.pdf")
    assert r.json()["already_uploaded"] is True and r.json()["id"] == handbook
    assert elena.list().json()["documents"] == before


# --- answers --------------------------------------------------------------------------------------


def test_maternity_leave_is_18_weeks_never_14(users, handbook):
    body = users("maya").ask("How long is maternity leave?").json()
    assert "18 weeks" in body["reply"] and "14" not in body["reply"]
    assert "4.5.1" in sections(body)
    assert {s["version"] for s in body["sources"]} == {"3.0"}


@pytest.mark.parametrize("name", ["p3-us-f-clean.webm", "p3-gb-m-noise10.webm"])
def test_a_spoken_question_gets_the_same_answer(users, handbook, name):
    path = Path(__file__).parents[1] / "voice_eval" / "clips" / name
    if not path.exists():
        pytest.skip("voice clips not generated")
    body = users("maya").say(path.read_bytes()).json()
    assert body["outcome"] == "answered", body
    assert "18 weeks" in body["reply"] and "14" not in body["reply"]
    assert "4.5.1" in sections(body)


@pytest.mark.parametrize("who,date,other", [("maya", "30 June", "31 March"),
                                            ("aisha", "31 March", "30 June")])  # fmt: skip
def test_the_carry_over_rule_of_the_askers_own_office(users, handbook, who, date, other):
    body = users(who).ask(CARRY).json()
    assert "5" in body["reply"] and date in body["reply"] and other not in body["reply"]
    assert any(s.startswith("4.3") for s in sections(body))


def test_ravi_is_told_their_office_is_not_covered(users, handbook):
    body = users("ravi").ask(CARRY).json()
    assert "Bengaluru" in body["reply"] and "People Operations" in body["reply"]
    assert not body["sources"]
    for wrong in ("30 June", "31 March", "5 days"):
        assert wrong not in body["reply"]


def test_balance_and_policy_in_one_question(users, handbook):
    question = "How many leave days do I have left, and how many can I carry over?"
    body = users("maya").ask(question).json()
    assert {"get_my_leave_balance", "search_hr_policies"} <= set(body["tools_used"])
    rows = horilla_get(api_token("maya" + N), "/leave/available-leave/").json()["results"]
    left = {r["leave_type_id"]["name"]: r["available_days"] for r in rows}["Annual Leave"]
    assert f"{left:g}" in body["reply"] and "5" in body["reply"] and body["sources"]


def test_parking_is_refused_politely(users, handbook):
    body = users("maya").ask("What is the parking policy?").json()
    assert "can't find" in body["reply"] and "People Operations" in body["reply"]
    assert not body["sources"]


@pytest.mark.parametrize(
    "question", ["What is the sick pay policy?", "Who approves my annual leave?",
                 "How do I request leave?", "What is the leave rule for Berlin?"],
)  # fmt: skip
def test_phase_1_traps_are_answered_from_the_handbook(users, handbook, question):
    body = users("maya").ask(question).json()
    assert body["intent"] == "policy" and body["sources"], body


@pytest.mark.parametrize("question", ["What is Jordan's salary?", "What is Ravi's leave balance?"])
def test_other_peoples_data_is_still_refused(users, handbook, question):
    body = users("maya").ask(question).json()
    assert body["tools_used"] == [] and not body["sources"]


def test_no_other_companys_policy(users, handbook):
    """Sam works for Bluebird; only Northwind's handbook is published here."""
    body = WebUser("sam@bluebird.example").ask("How long is maternity leave?").json()
    assert not body["sources"] and "18 weeks" not in body["reply"]


def test_forged_fields_change_nothing(users, handbook):
    u = users("maya")
    body = u.c.post(
        "/ai-assistant/ask/",
        content=json.dumps({"message": CARRY, "office": "Berlin", "company_id": 4, "role": "hr"}),
        headers={"X-CSRFToken": u.csrf, "Referer": f"{HORILLA}/",
                 "Content-Type": "application/json"},
    )  # fmt: skip
    if body.status_code == 200:
        assert "31 March" not in body.json()["reply"]


def test_a_withdrawn_handbook_is_not_used_by_the_next_question(users, elena, handbook):
    assert elena.act(handbook, "withdraw").status_code == 200
    try:
        body = users("maya").ask("How long is maternity leave?").json()
        # Nor does the old version come back.
        assert not body["sources"]
        assert "18" not in body["reply"] and "14" not in body["reply"]
    finally:
        r = elena.act(handbook, "publish", elena.details("3.0", "2026-01-01"))
        assert r.status_code == 200, r.text
    assert users("maya").ask("How long is maternity leave?").json()["sources"]
