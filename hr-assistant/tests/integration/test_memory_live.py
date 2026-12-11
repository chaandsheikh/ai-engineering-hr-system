"""Chat memory on the running stacks: Horilla's login and logout, real permissions, the real
database. Nothing here needs Claude. What a test changes in Horilla's demo data, it puts back."""

import time
from datetime import UTC, datetime

import httpx
import pytest

from tests.integration.helpers import (
    HORILLA,
    WebUser,
    api_token,
    db_password,
    django_shell,
    horilla_get,
    psql,
)

pytestmark = pytest.mark.integration
MAYA, JORDAN, RAVI = (f"{n}@northwind.example" for n in ("maya", "jordan", "ravi"))
NUMBER = {MAYA: 25, JORDAN: 24}
BALANCE = "How many annual leave days do I have left?"


def memory(email, columns):
    sql = f"select {columns} from chat_memory where horilla_employee_id = {NUMBER[email]}"
    return psql("ai_assistant", "ai_assistant_db", sql, password=db_password()).stdout.strip()


def remember(email, state='{"topic": "a test"}'):
    """What Claude would have noted."""
    sql = (
        f"update chat_memory set state = '{state}', summary = 'a test' "
        f"where horilla_employee_id = {NUMBER[email]}"
    )
    done = psql("ai_assistant", "ai_assistant_db", sql, password=db_password())
    assert done.stdout.strip() == "UPDATE 1"


def test_logging_out_of_horilla_forgets_the_chat_and_keeps_the_history():
    maya = WebUser(MAYA)
    maya.ask("hello")
    time.sleep(0.5)
    remember(MAYA)
    epoch = int(memory(MAYA, "epoch"))
    started = time.time()
    maya.logout()
    assert time.time() - started < 5
    assert memory(MAYA, "state::text, summary, epoch") == f"{{}}||{epoch + 1}"
    again = WebUser(MAYA)
    assert again.history().json()["messages"]
    reply = again.ask("what about the second one?").json()["reply"]
    assert "?" in reply or "full question" in reply


def test_a_forged_chat_number_changes_nothing():
    maya, ravi = WebUser(MAYA), WebUser(RAVI)
    mark = f"mark {time.time_ns()}"
    maya.ask(mark)
    for extra in ("?conversation_id=1", "?employee_id=25", "?horilla_employee_id=25"):
        body = ravi.c.get(f"/ai-assistant/history/{extra}").text
        assert mark not in body


def test_the_balance_follows_horilla_within_one_chat():
    """Maya 12 -> Jordan approves two days -> 10, in the same chat."""
    maya, tokens = WebUser(MAYA), {e: api_token(e) for e in (MAYA, JORDAN)}

    def call(method, email, path, **kw):
        headers = {"Authorization": f"Bearer {tokens[email]}"}
        return httpx.request(method, f"{HORILLA}/api/v1{path}", headers=headers, timeout=20, **kw)

    rows = horilla_get(tokens[MAYA], "/leave/available-leave/").json()["results"]
    annual = next(r for r in rows if r["leave_type_id"]["name"] == "Annual Leave")
    before, kind = annual["available_days"], annual["leave_type_id"]["id"]
    assert f"{before:g} days of Annual Leave" in maya.ask(BALANCE).json()["reply"]
    began = datetime.now(UTC).isoformat()
    total = django_shell(
        "from leave.models import AvailableLeave\n"
        "print(AvailableLeave.objects.entire().get(employee_id=25, "
        f"leave_type_id={kind}).total_leave_days)"
    )
    was = django_shell(
        "from leave.models import LeaveRequest\n"
        "print(max(LeaveRequest.objects.entire().values_list('id', flat=True), default=0))"
    )
    try:
        made = call(
            "POST", MAYA, "/leave/user-request/",
            json={"employee_id": 25, "leave_type_id": kind, "start_date": "2026-12-21",
                  "end_date": "2026-12-22", "start_date_breakdown": "full_day",
                  "end_date_breakdown": "full_day", "description": "memory test"},
        )  # fmt: skip
        assert made.status_code in (200, 201), made.text
        pk = next(
            r["id"]
            for r in horilla_get(tokens[MAYA], "/leave/user-request/").json()["results"]
            if r["start_date"] == "2026-12-21"
        )
        approved = call("PUT", JORDAN, f"/leave/approve/{pk}/", json={})
        assert approved.status_code == 200, approved.text
        after = maya.ask(BALANCE).json()["reply"]
        assert f"{before - 2:g} days of Annual Leave" in after, after
    finally:
        print(django_shell(
            "from leave.models import AvailableLeave, LeaveRequest\n"
            "from notifications.models import Notification\n"
            f"Notification.objects.filter(timestamp__gte='{began}', recipient_id__in=[24, 25], verb__icontains='leave request').delete()\n"
            f"LeaveRequest.objects.entire().filter(id__gt={int(was)}, employee_id=25).delete()\n"
            "AvailableLeave.objects.entire().filter(employee_id=25, "
            f"leave_type_id={kind}).update(available_days={before}, total_leave_days={total})\n"
            "print('restored')"
        ))  # fmt: skip
    assert f"{before:g} days of Annual Leave" in maya.ask(BALANCE).json()["reply"]


def test_a_manager_who_stops_being_one_is_refused_in_the_same_chat():
    jordan = WebUser(JORDAN)
    first = jordan.ask("Who is on leave this week?").json()
    assert first["intent"] == "team_leave" and "Leave requests you can see" in first["reply"]
    assert jordan.ask("and next week?").json()["intent"] == "team_leave"
    work = "from employee.models import EmployeeWorkInformation as W\n"
    ids = django_shell(
        work + "print(','.join(str(i) for i in W.objects.entire()"
        ".filter(reporting_manager_id=24).values_list('id', flat=True)))"
    )
    assert ids
    put = work + f"W.objects.entire().filter(id__in=[{ids}]).update(reporting_manager_id="
    try:
        django_shell(put + "None)\nprint('changed')")
        refused = jordan.ask("and next week?").json()["reply"]
        assert "don't let you see" in refused, refused
    finally:
        assert django_shell(put + "24)\nprint('restored')") == "restored"
    assert "you can see" in jordan.ask("and next week?").json()["reply"]
