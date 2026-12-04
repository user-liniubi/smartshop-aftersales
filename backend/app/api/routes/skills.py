from fastapi import APIRouter

from backend.app.agent.skills import build_default_skill_registry
from backend.app.api.dependencies import AgentUser

router = APIRouter(prefix="/agent/skills", tags=["agent"])


@router.get("")
def list_skills(current_user: AgentUser) -> list[dict]:
    """Return the versioned capability catalog for the internal agent console."""

    return [
        {
            "name": definition.name,
            "display_name": definition.display_name,
            "version": definition.version,
            "description": definition.description,
            "when_to_use": definition.when_to_use,
            "risk_level": definition.risk_level.value,
            "exposed_to_model": definition.exposed_to_model,
            "allowed_roles": sorted(definition.allowed_roles),
        }
        for definition in build_default_skill_registry().list(role=current_user.role)
    ]
