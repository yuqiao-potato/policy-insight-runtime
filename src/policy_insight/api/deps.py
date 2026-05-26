from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from policy_insight.core.config import get_settings
from policy_insight.db.session import get_db_session

SessionDep = Annotated[Session, Depends(get_db_session)]


@dataclass(slots=True)
class InternalAccessContext:
    operator_id: str
    auth_mode: str
    roles: frozenset[str]


def _authorization_token(authorization: str | None) -> str | None:
    if authorization is None:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def require_internal_api_access(
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
    x_operator_id: Annotated[str | None, Header(alias="X-Operator-Id")] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> InternalAccessContext:
    settings = get_settings()
    configured_key = str(getattr(settings, "internal_api_key", "") or "").strip()
    operator_id = (
        str(x_operator_id or "").strip()
        or str(getattr(settings, "internal_api_default_operator", "") or "").strip()
        or "internal_api"
    )
    roles = {
        "admin",
        "review",
        "ops",
    }
    admin_operators = {
        str(item).strip()
        for item in (getattr(settings, "internal_api_admin_operators", []) or [])
        if str(item).strip()
    }
    review_operators = {
        str(item).strip()
        for item in (getattr(settings, "internal_api_review_operators", []) or [])
        if str(item).strip()
    }
    ops_operators = {
        str(item).strip()
        for item in (getattr(settings, "internal_api_ops_operators", []) or [])
        if str(item).strip()
    }
    if admin_operators or review_operators or ops_operators:
        roles = set()
        if operator_id in admin_operators:
            roles.add("admin")
        if operator_id in review_operators or operator_id in admin_operators:
            roles.add("review")
        if operator_id in ops_operators or operator_id in admin_operators:
            roles.add("ops")
    if configured_key:
        provided_key = x_api_key or _authorization_token(authorization)
        if provided_key is None or not secrets.compare_digest(provided_key, configured_key):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing internal API key",
            )
        return InternalAccessContext(
            operator_id=operator_id,
            auth_mode="api_key",
            roles=frozenset(roles),
        )
    return InternalAccessContext(
        operator_id=operator_id,
        auth_mode="open",
        roles=frozenset(roles),
    )


def require_internal_role(
    access: InternalAccessContext, *required_roles: str
) -> InternalAccessContext:
    if not required_roles:
        return access
    if access.roles.intersection(required_roles):
        return access
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Operator is not allowed to access this internal API",
    )


def require_review_access(access: InternalAccessDep) -> InternalAccessContext:
    return require_internal_role(access, "review")


def require_ops_access(access: InternalAccessDep) -> InternalAccessContext:
    return require_internal_role(access, "ops")


InternalAccessDep = Annotated[InternalAccessContext, Depends(require_internal_api_access)]
ReviewAccessDep = Annotated[InternalAccessContext, Depends(require_review_access)]
OpsAccessDep = Annotated[InternalAccessContext, Depends(require_ops_access)]
