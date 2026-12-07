"""The only way hr-assistant reads HR data: Horilla's REST API, as the signed-in user."""

import logging
from typing import Any

import httpx

from app.core.config import Settings

logger = logging.getLogger(__name__)


class HorillaError(Exception):
    """Base class; the message is safe to show to the user."""


class NotSignedIn(HorillaError):
    """Horilla rejected the token (missing, invalid, expired, revoked, inactive user)."""


class NotAllowed(HorillaError):
    """The token is valid but Horilla's permissions refuse this data."""


class NotFound(HorillaError):
    pass


class Unavailable(HorillaError):
    """Horilla did not answer in time, could not be reached, or failed."""


def make_http_client(settings: Settings) -> httpx.AsyncClient:
    headers = {"Host": settings.horilla_host_header} if settings.horilla_host_header else {}
    timeout = httpx.Timeout(settings.request_timeout_seconds, connect=3.0)
    return httpx.AsyncClient(base_url=settings.horilla_base_url, headers=headers, timeout=timeout)


async def get_json(http: httpx.AsyncClient, path: str, token: str) -> Any:
    """GET a Horilla API path with the user's token and map failures to our errors."""
    try:
        response = await http.get(path, headers={"Authorization": f"Bearer {token}"})
    except httpx.TimeoutException:
        logger.warning("horilla timeout path=%s", path)
        raise Unavailable("Horilla took too long to answer.") from None
    except httpx.TransportError as exc:
        logger.warning("horilla unreachable path=%s error=%s", path, type(exc).__name__)
        raise Unavailable("Horilla cannot be reached right now.") from None

    status = response.status_code
    logger.info("horilla path=%s status=%s", path, status)
    if status == 200:
        try:
            return response.json()
        except ValueError:
            raise Unavailable("Horilla sent an answer that could not be read.") from None
    body = _safe_json(response)
    # Horilla uses 401 both for a bad token and, on some views, for "no permission".
    if status == 401 and isinstance(body, dict) and "message" in body:
        raise NotAllowed("Your Horilla permissions do not include this.")
    if status == 401:
        raise NotSignedIn("Please sign in to Horilla again.")
    if status == 403:
        raise NotAllowed("Your Horilla permissions do not include this.")
    if status == 404:
        raise NotFound("Horilla has no record of that for you.")
    raise Unavailable("Horilla could not answer right now.")


async def get_all(http: httpx.AsyncClient, path: str, token: str, max_pages: int = 10) -> list:
    """Collect the `results` of a paginated Horilla list (page numbers, not `next` URLs)."""
    rows: list = []
    for page in range(1, max_pages + 1):
        data = await get_json(http, f"{path}?page={page}", token)
        rows.extend(data.get("results", []))
        if not data.get("next"):
            break
    return rows


def _safe_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None
