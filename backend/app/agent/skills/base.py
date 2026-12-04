from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel
from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from backend.app.services.rag import RAGService


class SkillRiskLevel(StrEnum):
    READ_ONLY = "read_only"
    REQUIRES_CONFIRMATION = "requires_confirmation"
    BACKEND_ONLY = "backend_only"


@dataclass(frozen=True)
class SkillContext:
    """Trusted request values that are never accepted from model arguments."""

    session: Session
    session_id: int
    user_id: int
    rag_service: RAGService | None = None
    role: str = "consumer"
    confirmation_granted: bool = False


@dataclass(frozen=True)
class SkillDefinition:
    name: str
    display_name: str
    version: str
    description: str
    when_to_use: str
    arguments_model: type[BaseModel]
    handler: Callable[[SkillContext, BaseModel], dict[str, Any]]
    risk_level: SkillRiskLevel = SkillRiskLevel.READ_ONLY
    allowed_roles: frozenset[str] = field(default_factory=lambda: frozenset({"consumer", "agent"}))
    exposed_to_model: bool = True
    legacy_name: str | None = None


@dataclass(frozen=True)
class SkillExecutionResult:
    skill_name: str
    display_name: str
    version: str
    risk_level: SkillRiskLevel
    result: dict[str, Any]
