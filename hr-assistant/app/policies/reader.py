"""The facts that decide which documents a person may read or manage. Always Horilla's answer,
asked with the person's own token, every time; never the model, the browser or a document."""

import asyncio
import logging
from dataclasses import dataclass, replace

import httpx

from app.clients.horilla import HorillaError, NotSignedIn, get_json
from app.core.identity import CurrentUser

logger = logging.getLogger(__name__)

# employee.add_policy also marks who may read "HR only" documents: Horilla's API has no other
# sign of who works in HR (docs/RAG.md, limitations).
ADD, CHANGE, DELETE = "employee.add_policy", "employee.change_policy", "employee.delete_policy"


@dataclass(frozen=True)
class Reader:
    """None means Horilla did not say; SQL then shows nothing that depends on it."""

    company_id: int | None = None
    company_name: str = ""
    office: str | None = None
    contract: str | None = None
    is_hr: bool = False


async def has_permission(http: httpx.AsyncClient, user: CurrentUser, perm: str) -> bool:
    """Horilla answers 200 with an empty body for yes and 400 for no. Only 200 is a yes."""
    try:
        response = await http.get(
            "/api/v1/base/check-user-level",
            params={"perm": perm},
            headers={"Authorization": f"Bearer {user.token}"},
        )
    except httpx.HTTPError as exc:
        logger.warning("permission check failed perm=%s error=%s", perm, type(exc).__name__)
        return False
    return response.status_code == 200


async def read_profile(http: httpx.AsyncClient, user: CurrentUser) -> Reader:
    """Company, office and contract type from the person's own work record. Only these three
    are kept; the record's salary and contact fields are dropped here."""
    try:
        me = await get_json(http, f"/api/v1/employee/employees/{user.employee_id}/", user.token)
        record = me.get("employee_work_info_id")
        if not record:
            return Reader()
        path = f"/api/v1/employee/employee-work-information/{int(record)}/"
        work = await get_json(http, path, user.token)
        if work.get("employee_id") != user.employee_id:
            return Reader()
        return Reader(
            company_id=work.get("company_id"),
            company_name=work.get("company_name") or "",
            office=(work.get("location") or "").strip() or None,
            contract=(work.get("employee_type_name") or "").strip() or None,
        )
    except NotSignedIn:
        raise
    except (HorillaError, AttributeError, TypeError, ValueError):
        logger.warning("no policy reader facts employee=%s", user.employee_id)
        return Reader()


async def read_reader(http: httpx.AsyncClient, user: CurrentUser) -> Reader:
    profile, is_hr = await asyncio.gather(read_profile(http, user), has_permission(http, user, ADD))
    return replace(profile, is_hr=is_hr)
