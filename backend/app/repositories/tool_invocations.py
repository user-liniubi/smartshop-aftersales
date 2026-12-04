from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import ToolInvocation


def add_tool_invocation(
    session: Session,
    *,
    session_id: int,
    tool_name: str,
    skill_version: str | None = None,
    risk_level: str | None = None,
    requires_confirmation: bool = False,
    grounded: bool | None = None,
    citation_count: int = 0,
    arguments: dict[str, Any],
    result: dict[str, Any],
    status: str,
    error_code: str | None,
    latency_ms: int,
) -> ToolInvocation:
    invocation = ToolInvocation(
        session_id=session_id,
        tool_name=tool_name,
        skill_version=skill_version,
        risk_level=risk_level,
        requires_confirmation=requires_confirmation,
        grounded=grounded,
        citation_count=citation_count,
        arguments_json=arguments,
        result_json=result,
        status=status,
        error_code=error_code,
        latency_ms=latency_ms,
    )
    session.add(invocation)
    session.commit()
    session.refresh(invocation)
    return invocation


def list_skill_invocations(
    session: Session,
    *,
    session_id: int,
    limit: int = 50,
) -> list[ToolInvocation]:
    return list(
        session.scalars(
            select(ToolInvocation)
            .where(ToolInvocation.session_id == session_id)
            .order_by(ToolInvocation.created_at.desc(), ToolInvocation.id.desc())
            .limit(limit)
        )
    )
