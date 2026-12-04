import httpx

from app.core.config import Settings


class HorillaClient:
    """Async client for the Horilla REST API. Calls are made as the signed-in user."""

    def __init__(self, settings: Settings, token: str):
        self._client = httpx.AsyncClient(
            base_url=settings.horilla_base_url,
            timeout=settings.request_timeout_seconds,
            headers={"Authorization": f"Bearer {token}"},
        )

    async def get(self, path: str) -> dict:
        response = await self._client.get(path)
        response.raise_for_status()
        return response.json()

    async def aclose(self) -> None:
        await self._client.aclose()
