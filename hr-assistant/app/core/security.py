import secrets
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status

from app.core.config import Settings, get_settings


def require_assistant_secret(
    settings: Annotated[Settings, Depends(get_settings)],
    x_assistant_secret: Annotated[str, Header()] = "",
) -> None:
    """Only Horilla's bridge knows the shared secret."""
    expected = settings.assistant_shared_secret.get_secret_value()
    if not secrets.compare_digest(x_assistant_secret, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not allowed")
