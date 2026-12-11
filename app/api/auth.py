"""Single operator authorization; not a multi-tenant identity system."""

import secrets

from fastapi import Header, HTTPException

from app.config import settings


async def require_operator(authorization: str | None = Header(default=None)) -> None:
    if not settings.operator_token:
        raise HTTPException(503, "Operator access is not configured")
    expected = "Bearer " + settings.operator_token
    if authorization is None or not secrets.compare_digest(
        authorization.encode(), expected.encode()
    ):
        raise HTTPException(
            401, "Operator authorization required", headers={"WWW-Authenticate": "Bearer"}
        )
