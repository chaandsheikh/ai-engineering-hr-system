"""Every Horilla call the actions make, and the only writes in hr-assistant. Fixed paths, whole
numbers and dates only, always with the token of the person acting: Horilla checks each one.

  POST   /api/v1/leave/user-request/        ask for leave (Horilla adds the employee itself)
  DELETE /api/v1/leave/user-request/<id>/   withdraw one's own request while it is waiting
  PUT    /api/v1/leave/approve/<id>/        the manager approves (never the requester)
  PUT    /api/v1/leave/reject/<id>/         the manager rejects

Verified on 14 Dec 2026 inside a rolled-back transaction (docs/ACTIONS.md, section 3)."""

from dataclasses import dataclass
from datetime import date

import httpx

from app.clients.horilla import NotAllowed, NotFound, get_all, get_json, write

USER_REQUESTS = "/api/v1/leave/user-request/"


@dataclass(frozen=True)
class Balance:
    leave_type_id: int
    leave_type: str
    days: float


@dataclass(frozen=True)
class LeaveRequest:
    id: int
    employee_id: int | None
    employee: str | None
    leave_type_id: int
    leave_type: str
    start: date
    end: date
    days: float
    status: str

    def details(self) -> dict:
        """What a manager's yes is bound to: if any of this changes, the card no longer holds."""
        return {
            "request_id": self.id,
            "employee_id": self.employee_id,
            "leave_type_id": self.leave_type_id,
            "start_date": self.start.isoformat(),
            "end_date": self.end.isoformat(),
            "days": self.days,
        }


async def whoami(http: httpx.AsyncClient, token: str) -> int:
    home = await get_json(http, "/api/v1/mobile/home/", token)
    return int(home["employee"]["id"])


async def balances(http: httpx.AsyncClient, token: str) -> list[Balance]:
    rows = await get_all(http, "/api/v1/leave/available-leave/", token)
    return [
        Balance(
            int(r["leave_type_id"]["id"]),
            r["leave_type_id"]["name"],
            float(r["available_days"]) + float(r.get("carryforward_days") or 0),
        )
        for r in rows
    ]


async def my_requests(http: httpx.AsyncClient, token: str) -> list[LeaveRequest]:
    return [_request(r) for r in await get_all(http, USER_REQUESTS, token)]


async def my_request_note(http: httpx.AsyncClient, token: str, request_id: int) -> str:
    """The description of one of the user's own requests (the list leaves it out)."""
    data = await get_json(http, f"{USER_REQUESTS}{int(request_id)}/", token)
    return str(data.get("description") or "")


async def team_waiting(http: httpx.AsyncClient, token: str) -> list[LeaveRequest]:
    """Requests waiting for a decision that Horilla lets this user oversee (403 for staff)."""
    rows = await get_all(http, "/api/v1/leave/request/", token, max_pages=2)
    return [_request(r) for r in rows if r.get("status") == "requested"]


async def team_request_status(http: httpx.AsyncClient, token: str, request_id: int) -> str | None:
    """The status of one request this manager may see, decided or not; None if Horilla says no."""
    try:
        data = await get_json(http, f"/api/v1/leave/request/{int(request_id)}/", token)
    except (NotAllowed, NotFound):
        return None
    return str(data.get("status")) if isinstance(data, dict) else None


async def create(http: httpx.AsyncClient, token: str, args: dict, key: str) -> tuple[int, dict]:
    note = " ".join(p for p in (args.get("reason"), f"(AI assistant ref {key})") if p)
    body = {
        "leave_type_id": int(args["leave_type_id"]),
        "start_date": args["start_date"],
        "end_date": args["end_date"],
        "description": note,
    }
    return await write(http, "POST", USER_REQUESTS, token, body)


async def withdraw(http: httpx.AsyncClient, token: str, request_id: int) -> tuple[int, dict]:
    return await write(http, "DELETE", f"{USER_REQUESTS}{int(request_id)}/", token)


async def decide(http: httpx.AsyncClient, token: str, request_id: int, approve: bool):
    verb = "approve" if approve else "reject"
    return await write(http, "PUT", f"/api/v1/leave/{verb}/{int(request_id)}/", token)


def _request(r: dict) -> LeaveRequest:
    person = r.get("employee_id") if isinstance(r.get("employee_id"), dict) else {}
    return LeaveRequest(
        id=int(r["id"]),
        employee_id=int(person["id"]) if person.get("id") is not None else None,
        employee=person.get("full_name"),
        leave_type_id=int(r["leave_type_id"]["id"]),
        leave_type=r["leave_type_id"]["name"],
        start=date.fromisoformat(r["start_date"]),
        end=date.fromisoformat(r["end_date"]),
        days=float(r["requested_days"]),
        status=str(r["status"]),
    )
