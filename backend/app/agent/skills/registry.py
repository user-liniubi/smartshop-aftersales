from __future__ import annotations

import time
from typing import Any

from pydantic import ValidationError

from backend.app.agent.skills.base import (
    SkillContext,
    SkillDefinition,
    SkillExecutionResult,
    SkillRiskLevel,
)
from backend.app.core.exceptions import AppError
from backend.app.models import ToolInvocationStatus
from backend.app.repositories.chat import get_session_owned_by_user
from backend.app.repositories.tool_invocations import add_tool_invocation
from backend.app.services.observability import observe_span


class SkillRegistry:
    """Register, filter and execute strict, auditable agent capabilities."""

    def __init__(self) -> None:
        self._definitions: dict[str, SkillDefinition] = {}
        self._aliases: dict[str, str] = {}

    def register(self, definition: SkillDefinition) -> None:
        if definition.name in self._definitions:
            raise ValueError(f"Duplicate skill: {definition.name}")
        self._definitions[definition.name] = definition
        if definition.legacy_name:
            self._aliases[definition.legacy_name] = definition.name

    def get(self, name: str) -> SkillDefinition | None:
        canonical = self._aliases.get(name, name)
        return self._definitions.get(canonical)

    def list(self, *, role: str | None = None) -> list[SkillDefinition]:
        definitions = list(self._definitions.values())
        if role is not None:
            definitions = [
                definition for definition in definitions if role in definition.allowed_roles
            ]
        return definitions

    def model_schemas(
        self,
        *,
        role: str = "consumer",
        names: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Expose only model-safe skills with strict business argument schemas."""

        return [
            {
                "type": "function",
                "function": {
                    "name": definition.name,
                    "description": f"{definition.description} {definition.when_to_use}".strip(),
                    "parameters": definition.arguments_model.model_json_schema(),
                },
            }
            for definition in self.list(role=role)
            if definition.exposed_to_model
            and definition.risk_level == SkillRiskLevel.READ_ONLY
            and (names is None or definition.name in names)
        ]

    def execute(
        self,
        *,
        context: SkillContext,
        skill_name: str,
        arguments: dict[str, Any],
        confirmation_granted: bool = False,
    ) -> SkillExecutionResult:
        started_at = time.perf_counter()
        chat_session = get_session_owned_by_user(
            context.session,
            session_id=context.session_id,
            user_id=context.user_id,
        )
        if chat_session is None:
            raise AppError(
                status_code=404,
                code="chat_session_not_found",
                message="会话不存在",
            )

        definition = self.get(skill_name)
        if definition is None:
            self._record(
                context=context,
                definition=None,
                skill_name=skill_name,
                arguments={"redacted": True},
                result={"error": "skill_not_allowed"},
                status=ToolInvocationStatus.BLOCKED,
                error_code="skill_not_allowed",
                started_at=started_at,
            )
            raise AppError(
                status_code=400,
                code="skill_not_allowed",
                message="Skill 调用不被允许",
            )

        if context.role not in definition.allowed_roles:
            self._record(
                context=context,
                definition=definition,
                skill_name=definition.name,
                arguments={"redacted": True},
                result={"error": "skill_role_forbidden"},
                status=ToolInvocationStatus.BLOCKED,
                error_code="skill_role_forbidden",
                started_at=started_at,
            )
            raise AppError(
                status_code=403,
                code="skill_role_forbidden",
                message="当前角色无权调用该 Skill",
            )

        if definition.risk_level == SkillRiskLevel.REQUIRES_CONFIRMATION and not (
            context.confirmation_granted or confirmation_granted
        ):
            self._record(
                context=context,
                definition=definition,
                skill_name=definition.name,
                arguments={"redacted": True},
                result={"error": "skill_confirmation_required"},
                status=ToolInvocationStatus.BLOCKED,
                error_code="skill_confirmation_required",
                started_at=started_at,
            )
            raise AppError(
                status_code=409,
                code="skill_confirmation_required",
                message="该 Skill 需要用户确认或人工审批",
            )

        try:
            parsed_arguments = definition.arguments_model.model_validate(arguments)
        except ValidationError:
            self._record(
                context=context,
                definition=definition,
                skill_name=definition.name,
                arguments={"redacted": True},
                result={"error": "skill_arguments_invalid"},
                status=ToolInvocationStatus.BLOCKED,
                error_code="skill_arguments_invalid",
                started_at=started_at,
            )
            raise AppError(
                status_code=422,
                code="skill_arguments_invalid",
                message="Skill 参数不合法",
            ) from None

        try:
            with observe_span(
                name=f"skill.{definition.name}",
                as_type="tool",
                input=parsed_arguments.model_dump(mode="json"),
                metadata={
                    "session_id": context.session_id,
                    "skill_version": definition.version,
                    "risk_level": definition.risk_level.value,
                },
            ) as span:
                result = definition.handler(context, parsed_arguments)
                span.update(
                    output=result,
                    metadata={"result_code": "success"},
                )
        except AppError as exc:
            self._record(
                context=context,
                definition=definition,
                skill_name=definition.name,
                arguments=parsed_arguments.model_dump(mode="json"),
                result={"error": exc.code},
                status=ToolInvocationStatus.ERROR,
                error_code=exc.code,
                started_at=started_at,
            )
            raise
        except Exception:
            self._record(
                context=context,
                definition=definition,
                skill_name=definition.name,
                arguments=parsed_arguments.model_dump(mode="json"),
                result={"error": "skill_execution_failed"},
                status=ToolInvocationStatus.ERROR,
                error_code="skill_execution_failed",
                started_at=started_at,
            )
            raise AppError(
                status_code=500,
                code="skill_execution_failed",
                message="Skill 执行失败",
            ) from None

        self._record(
            context=context,
            definition=definition,
            skill_name=definition.name,
            arguments=parsed_arguments.model_dump(mode="json"),
            result=result,
            status=ToolInvocationStatus.SUCCESS,
            error_code=None,
            started_at=started_at,
        )
        return SkillExecutionResult(
            skill_name=definition.name,
            display_name=definition.display_name,
            version=definition.version,
            risk_level=definition.risk_level,
            result=result,
        )

    @staticmethod
    def _record(
        *,
        context: SkillContext,
        definition: SkillDefinition | None,
        skill_name: str,
        arguments: dict[str, Any],
        result: dict[str, Any],
        status: ToolInvocationStatus,
        error_code: str | None,
        started_at: float,
    ) -> None:
        citations = result.get("citations")
        grounded = result.get("grounded")
        add_tool_invocation(
            context.session,
            session_id=context.session_id,
            tool_name=skill_name[:64],
            skill_version=(definition.version if definition else None),
            risk_level=(definition.risk_level.value if definition else None),
            requires_confirmation=bool(
                definition and definition.risk_level == SkillRiskLevel.REQUIRES_CONFIRMATION
            ),
            grounded=grounded if isinstance(grounded, bool) else None,
            citation_count=len(citations) if isinstance(citations, list) else 0,
            arguments=arguments,
            result=result,
            status=status.value,
            error_code=error_code,
            latency_ms=max(0, int((time.perf_counter() - started_at) * 1000)),
        )
