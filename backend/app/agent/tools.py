"""Compatibility adapter from the legacy tool API to versioned agent skills."""

from typing import Any

from backend.app.agent.schemas import ToolExecutionResult
from backend.app.agent.skills import (
    SkillContext,
    SkillRegistry,
    build_default_skill_registry,
)

GET_MY_ORDER = "order_lookup"
SEARCH_AFTER_SALES_POLICY = "policy_grounding"
SEARCH_PRODUCTS = "product_lookup"

ToolContext = SkillContext


class ToolRegistry:
    """Keep the old call surface while executing the new Skill Registry."""

    def __init__(self, registry: SkillRegistry | None = None) -> None:
        self.registry = registry or build_default_skill_registry()

    def model_schemas(self) -> list[dict[str, Any]]:
        return self.registry.model_schemas()

    def execute(
        self,
        *,
        context: SkillContext,
        tool_name: str,
        arguments: dict[str, Any],
        confirmation_granted: bool = False,
    ) -> ToolExecutionResult:
        result = self.registry.execute(
            context=context,
            skill_name=tool_name,
            arguments=arguments,
            confirmation_granted=confirmation_granted,
        )
        return ToolExecutionResult(
            tool_name=result.skill_name,
            result=result.result,
        )
