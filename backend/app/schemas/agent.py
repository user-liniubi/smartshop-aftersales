from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from backend.app.schemas.chat import ChatMessageResponse, ChatSessionResponse
from backend.app.schemas.handoff import HandoffResponse
from backend.app.schemas.order import OrderResponse


class AgentSessionContextResponse(BaseModel):
    session: ChatSessionResponse
    messages: list[ChatMessageResponse]
    handoff: HandoffResponse
    order: OrderResponse | None = None
    skills: list["SkillInvocationResponse"] = Field(default_factory=list)


class SkillInvocationResponse(BaseModel):
    id: int
    skill_name: str
    skill_version: str | None
    risk_level: str | None
    requires_confirmation: bool
    grounded: bool | None
    citation_count: int
    status: str
    error_code: str | None
    latency_ms: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


AgentSessionContextResponse.model_rebuild()
