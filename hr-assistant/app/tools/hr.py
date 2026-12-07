"""Allowlisted, read-only Horilla calls. Each takes the verified user and nothing else that
could choose whose data is read; Horilla's own permissions decide what comes back.

Only the fields an answer needs are kept: no salary, email, phone, bank or payroll data."""

from dataclasses import dataclass

import httpx

from app.clients.horilla import NotAllowed, get_all
from app.core.identity import CurrentUser


@dataclass(frozen=True)
class Balance:
    leave_type: str
    available_days: float


@dataclass(frozen=True)
class LeaveItem:
    employee: str | None
    leave_type: str
    start_date: str
    end_date: str
    days: float
    status: str


@dataclass(frozen=True)
class Person:
    employee_id: int
    name: str
    job: str | None
    department: str | None
    manager: str | None
    location: str | None
    joined: str | None


async def leave_balances(http: httpx.AsyncClient, user: CurrentUser) -> list[Balance]:
    rows = await get_all(http, "/api/v1/leave/available-leave/", user.token)
    return [Balance(r["leave_type_id"]["name"], float(r["available_days"])) for r in rows]


async def my_leave_requests(http: httpx.AsyncClient, user: CurrentUser) -> list[LeaveItem]:
    rows = await get_all(http, "/api/v1/leave/user-request/", user.token)
    return [_leave_item(r, employee=None) for r in rows]


async def team_leave_requests(http: httpx.AsyncClient, user: CurrentUser) -> list[LeaveItem]:
    """Requests Horilla lets this user oversee (403 for ordinary employees)."""
    rows = await get_all(http, "/api/v1/leave/request/", user.token)
    return [_leave_item(r, employee=r["employee_id"]["full_name"]) for r in rows]


async def visible_people(http: httpx.AsyncClient, user: CurrentUser) -> list[Person]:
    """Work records Horilla shows this user: self for employees, team for managers, all for HR."""
    rows = await get_all(http, "/api/v1/employee/employee-work-information/", user.token)
    names = await _names(http, user)
    return [
        Person(
            employee_id=r["employee_id"],
            name=names.get(r["employee_id"], "Unknown"),
            job=r.get("job_position_name"),
            department=r.get("department_name"),
            manager=_full(
                r.get("reporting_manager_first_name"), r.get("reporting_manager_last_name")
            ),
            location=r.get("location"),
            joined=r.get("date_joining"),
        )
        for r in rows
    ]


async def my_profile(http: httpx.AsyncClient, user: CurrentUser) -> Person:
    for person in await visible_people(http, user):
        if person.employee_id == user.employee_id:
            return person
    raise NotAllowed("Horilla shows no work record for you.")


async def find_colleague(http: httpx.AsyncClient, user: CurrentUser, name: str) -> Person | None:
    """A colleague the user may see, matched by name inside Horilla's scoped work records.
    Returns None when no visible record matches, which covers 'not allowed' too."""
    wanted = name.casefold()
    for person in await visible_people(http, user):
        if person.employee_id == user.employee_id:
            continue
        if wanted in person.name.casefold().split() or wanted == person.name.casefold():
            return person
    return None


async def directory_names(http: httpx.AsyncClient, user: CurrentUser) -> list[str]:
    """Names Horilla lists to this user; used only to recognise a name in a question."""
    return list((await _names(http, user)).values())


async def _names(http: httpx.AsyncClient, user: CurrentUser) -> dict[int, str]:
    rows = await get_all(http, "/api/v1/employee/list/employees/", user.token)
    return {
        r["id"]: _full(r.get("employee_first_name"), r.get("employee_last_name")) or "Unknown"
        for r in rows
    }


def _leave_item(r: dict, employee: str | None) -> LeaveItem:
    return LeaveItem(
        employee=employee,
        leave_type=r["leave_type_id"]["name"],
        start_date=r["start_date"],
        end_date=r["end_date"],
        days=float(r["requested_days"]),
        status=r["status"],
    )


def _full(first: str | None, last: str | None) -> str | None:
    name = " ".join(p for p in (first, last) if p)
    return name or None
