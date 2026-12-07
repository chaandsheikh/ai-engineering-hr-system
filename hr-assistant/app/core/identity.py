"""Who is asking: always Horilla's answer for the forwarded token, never the request body."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status

from app.clients.horilla import HorillaError, NotSignedIn, Unavailable, get_json
from app.core.security import require_assistant_secret


@dataclass(frozen=True)
class CurrentUser:
    employee_id: int
    name: str
    role: str
    permissions: dict[str, bool]
    token: str  # forwarded to Horilla only; never logged, stored or returned


async def get_current_user(
    request: Request,
    _secret: Annotated[None, Depends(require_assistant_secret)],
    x_horilla_token: Annotated[str, Header()] = "",
) -> CurrentUser:
    if not x_horilla_token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please sign in to Horilla again.")
    try:
        home = await get_json(request.app.state.horilla, "/api/v1/mobile/home/", x_horilla_token)
        employee = home["employee"]
        capabilities = home.get("capabilities", {})
        return CurrentUser(
            employee_id=int(employee["id"]),
            name=str(employee.get("name", "")),
            role=str(capabilities.get("role", "employee")),
            permissions=dict(capabilities.get("permissions", {})),
            token=x_horilla_token,
        )
    except NotSignedIn as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from None
    except Unavailable as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from None
    except (HorillaError, KeyError, TypeError, ValueError):
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Horilla sent an answer that could not be read."
        ) from None


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]
