from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.mysql import LONGBLOB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.enums import (
    AfterSalesTicketStatus,
    AgentDecisionStatus,
    HandoffSource,
    HandoffStatus,
    IngestionJobStatus,
    KnowledgeCategory,
    KnowledgeDocumentStatus,
    OrderSelectionState,
    OrderStatus,
    RefundExecutionStatus,
    SenderType,
    SessionStatus,
    ToolInvocationStatus,
    UserRole,
    WorkflowState,
)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('consumer', 'agent')",
            name="valid_role",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default=UserRole.CONSUMER.value)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    orders: Mapped[list[Order]] = relationship(back_populates="user")
    chat_sessions: Mapped[list[ChatSession]] = relationship(back_populates="user")
    claimed_handoffs: Mapped[list[Handoff]] = relationship(back_populates="agent")
    after_sales_tickets: Mapped[list[AfterSalesTicket]] = relationship(
        back_populates="user",
        foreign_keys="AfterSalesTicket.user_id",
    )
    reviewed_after_sales_tickets: Mapped[list[AfterSalesTicket]] = relationship(
        back_populates="reviewer",
        foreign_keys="AfterSalesTicket.reviewer_id",
    )


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("price >= 0", name="valid_price"),
        CheckConstraint("stock_quantity >= 0", name="valid_stock_quantity"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    specs_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    price: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        default=Decimal("0.00"),
        server_default="0.00",
    )
    stock_quantity: Mapped[int] = mapped_column(default=0, server_default="0")
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default="1",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    orders: Mapped[list[Order]] = relationship(back_populates="product")


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'paid', 'shipped', 'delivered', 'cancelled')",
            name="valid_status",
        ),
        Index("ix_orders_user_id_created_at", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
    )
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"),
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default=OrderStatus.PENDING.value,
    )
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    paid_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        default=Decimal("0.00"),
        server_default="0.00",
    )
    shipping_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2),
        default=Decimal("0.00"),
        server_default="0.00",
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        default="CNY",
        server_default="CNY",
    )
    carrier: Mapped[str | None] = mapped_column(String(50), nullable=True)
    tracking_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    logistics_status: Mapped[str] = mapped_column(
        String(32),
        default="not_shipped",
        server_default="not_shipped",
    )
    logistics_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    user: Mapped[User] = relationship(back_populates="orders")
    product: Mapped[Product] = relationship(back_populates="orders")
    after_sales_tickets: Mapped[list[AfterSalesTicket]] = relationship(
        back_populates="order",
    )


class ChatSession(Base):
    __tablename__ = "chat_sessions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('open', 'need_human', 'human_active', 'closed')",
            name="valid_status",
        ),
        CheckConstraint(
            "workflow_state IN "
            "('collecting_info', 'awaiting_order_selection', 'checking_order', 'checking_policy', "
            "'answer_ready', 'need_human', 'resolved')",
            name="valid_workflow_state",
        ),
        CheckConstraint(
            "order_selection_state IN ('none', 'awaiting_selection', 'selected')",
            name="valid_order_selection_state",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default=SessionStatus.OPEN.value,
    )
    intent: Mapped[str | None] = mapped_column(String(50), nullable=True)
    slots_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    selected_order_id: Mapped[int | None] = mapped_column(
        ForeignKey("orders.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    candidate_order_ids_json: Mapped[list[int]] = mapped_column(JSON, default=list)
    order_selection_state: Mapped[str] = mapped_column(
        String(24),
        default=OrderSelectionState.NONE.value,
        server_default=OrderSelectionState.NONE.value,
    )
    control_version: Mapped[int] = mapped_column(
        default=0,
        server_default="0",
    )
    workflow_state: Mapped[str] = mapped_column(
        String(32),
        default=WorkflowState.COLLECTING_INFO.value,
        server_default=WorkflowState.COLLECTING_INFO.value,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    user: Mapped[User] = relationship(back_populates="chat_sessions")
    selected_order: Mapped[Order | None] = relationship(foreign_keys=[selected_order_id])
    messages: Mapped[list[ChatMessage]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
    )
    handoff: Mapped[Handoff | None] = relationship(
        back_populates="session",
        uselist=False,
        cascade="all, delete-orphan",
    )
    tool_invocations: Mapped[list[ToolInvocation]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
    )
    after_sales_ticket: Mapped[AfterSalesTicket | None] = relationship(
        back_populates="session",
        uselist=False,
        cascade="all, delete-orphan",
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (
        CheckConstraint(
            "sender_type IN ('consumer', 'agent', 'assistant', 'system')",
            name="valid_sender_type",
        ),
        Index("ix_chat_messages_session_id_created_at", "session_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("chat_sessions.id", ondelete="CASCADE"),
    )
    sender_type: Mapped[str] = mapped_column(
        String(20),
        default=SenderType.CONSUMER.value,
    )
    content: Mapped[str] = mapped_column(Text)
    citations_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    session: Mapped[ChatSession] = relationship(back_populates="messages")


class Handoff(Base):
    __tablename__ = "handoffs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'claimed', 'closed')",
            name="valid_status",
        ),
        CheckConstraint(
            "source IN ('user', 'ai', 'rule')",
            name="valid_source",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("chat_sessions.id", ondelete="CASCADE"),
        unique=True,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default=HandoffStatus.PENDING.value,
    )
    agent_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    reason: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(
        String(20),
        default=HandoffSource.USER.value,
        server_default=HandoffSource.USER.value,
    )
    claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    session: Mapped[ChatSession] = relationship(back_populates="handoff")
    agent: Mapped[User | None] = relationship(back_populates="claimed_handoffs")


class ToolInvocation(Base):
    __tablename__ = "tool_invocations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('success', 'error', 'blocked')",
            name="valid_status",
        ),
        Index("ix_tool_invocations_session_id_created_at", "session_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("chat_sessions.id", ondelete="CASCADE"),
    )
    tool_name: Mapped[str] = mapped_column(String(64))
    skill_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    risk_level: Mapped[str | None] = mapped_column(String(32), nullable=True)
    requires_confirmation: Mapped[bool] = mapped_column(default=False)
    grounded: Mapped[bool | None] = mapped_column(nullable=True)
    citation_count: Mapped[int] = mapped_column(default=0)
    arguments_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(
        String(20),
        default=ToolInvocationStatus.SUCCESS.value,
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    latency_ms: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    session: Mapped[ChatSession] = relationship(back_populates="tool_invocations")


class GraphCheckpoint(Base):
    __tablename__ = "graph_checkpoints"
    __table_args__ = (Index("ix_graph_checkpoints_thread_created", "thread_id", "created_at"),)

    thread_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    checkpoint_ns: Mapped[str] = mapped_column(String(128), primary_key=True)
    checkpoint_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    parent_checkpoint_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    checkpoint_data: Mapped[bytes] = mapped_column(
        LargeBinary().with_variant(LONGBLOB(), "mysql"),
    )
    checkpoint_data_type: Mapped[str] = mapped_column(String(64))
    metadata_data: Mapped[bytes] = mapped_column(
        LargeBinary().with_variant(LONGBLOB(), "mysql"),
    )
    metadata_data_type: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class GraphCheckpointBlob(Base):
    __tablename__ = "graph_checkpoint_blobs"

    thread_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    checkpoint_ns: Mapped[str] = mapped_column(String(128), primary_key=True)
    channel: Mapped[str] = mapped_column(String(128), primary_key=True)
    version: Mapped[str] = mapped_column(String(128), primary_key=True)
    type_name: Mapped[str] = mapped_column(String(64))
    data: Mapped[bytes] = mapped_column(
        LargeBinary().with_variant(LONGBLOB(), "mysql"),
    )


class GraphCheckpointWrite(Base):
    __tablename__ = "graph_checkpoint_writes"

    thread_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    checkpoint_ns: Mapped[str] = mapped_column(String(128), primary_key=True)
    checkpoint_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    write_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_path: Mapped[str] = mapped_column(String(256), default="")
    channel: Mapped[str] = mapped_column(String(128))
    type_name: Mapped[str] = mapped_column(String(64))
    data: Mapped[bytes] = mapped_column(
        LargeBinary().with_variant(LONGBLOB(), "mysql"),
    )


class AfterSalesTicket(Base):
    __tablename__ = "after_sales_tickets"
    __table_args__ = (
        CheckConstraint(
            "request_type IN ('return', 'exchange', 'repair', 'compensation')",
            name="valid_request_type",
        ),
        CheckConstraint(
            "status IN ('pending_approval', 'approved', 'rejected', 'cancelled')",
            name="valid_status",
        ),
        CheckConstraint(
            "eligibility_result IS NULL OR "
            "eligibility_result IN ('eligible', 'need_human_review', 'not_eligible')",
            name="valid_eligibility_result",
        ),
        Index(
            "ix_after_sales_tickets_status_created_at",
            "status",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("chat_sessions.id", ondelete="CASCADE"),
        unique=True,
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        index=True,
    )
    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id", ondelete="RESTRICT"),
        index=True,
    )
    request_type: Mapped[str] = mapped_column(String(20))
    issue_description: Mapped[str] = mapped_column(Text)
    policy_citations_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON,
        default=list,
    )
    eligibility_result: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )
    eligibility_reason: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    refund_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 2),
        nullable=True,
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        default="CNY",
        server_default="CNY",
    )
    rule_version: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        default=AfterSalesTicketStatus.PENDING_APPROVAL.value,
        server_default=AfterSalesTicketStatus.PENDING_APPROVAL.value,
    )
    reviewer_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    active_dedup_key: Mapped[str | None] = mapped_column(
        String(128),
        unique=True,
        nullable=True,
        index=True,
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    cancelled_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    session: Mapped[ChatSession] = relationship(back_populates="after_sales_ticket")
    user: Mapped[User] = relationship(
        back_populates="after_sales_tickets",
        foreign_keys=[user_id],
    )
    order: Mapped[Order] = relationship(back_populates="after_sales_tickets")
    reviewer: Mapped[User | None] = relationship(
        back_populates="reviewed_after_sales_tickets",
        foreign_keys=[reviewer_id],
    )
    cancelled_by: Mapped[User | None] = relationship(foreign_keys=[cancelled_by_id])
    events: Mapped[list[AfterSalesTicketEvent]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="AfterSalesTicketEvent.created_at, AfterSalesTicketEvent.id",
    )
    agent_decision: Mapped[AgentDecision | None] = relationship(
        back_populates="ticket",
        uselist=False,
        cascade="all, delete-orphan",
    )
    refund_execution: Mapped[RefundExecution | None] = relationship(
        back_populates="ticket",
        uselist=False,
        cascade="all, delete-orphan",
    )

    @property
    def policy_citations(self) -> list[dict[str, Any]]:
        return self.policy_citations_json or []


class AfterSalesTicketEvent(Base):
    __tablename__ = "after_sales_ticket_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('created', 'approved', 'rejected', 'cancelled', 'system_note')",
            name="valid_event_type",
        ),
        CheckConstraint(
            "actor_type IN ('consumer', 'agent', 'system', 'ai')",
            name="valid_actor_type",
        ),
        Index(
            "ix_after_sales_ticket_events_ticket_id_created_at",
            "ticket_id",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey("after_sales_tickets.id", ondelete="CASCADE"),
    )
    event_type: Mapped[str] = mapped_column(String(32))
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actor_type: Mapped[str] = mapped_column(String(20))
    actor_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    ticket: Mapped[AfterSalesTicket] = relationship(back_populates="events")

    actor: Mapped[User | None] = relationship(foreign_keys=[actor_id])


class RefundAuthorizationRule(Base):
    __tablename__ = "refund_authorization_rules"
    __table_args__ = (
        CheckConstraint("min_amount >= 0", name="valid_min_amount"),
        CheckConstraint("max_amount >= min_amount", name="valid_amount_range"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    scenario_code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120))
    min_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    max_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    version: Mapped[int] = mapped_column(default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class AgentDecision(Base):
    __tablename__ = "agent_decisions"
    __table_args__ = (
        CheckConstraint(
            "decision_status IN "
            "('auto_approved', 'manually_approved', 'manual_review', 'rejected')",
            name="valid_decision_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey("after_sales_tickets.id", ondelete="CASCADE"),
        unique=True,
    )
    scenario_code: Mapped[str] = mapped_column(String(64))
    rule_version: Mapped[int]
    authorization_min: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    authorization_max: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    suggested_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    available_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3), nullable=True)
    analysis: Mapped[str] = mapped_column(Text, default="")
    policy_citations_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    validation_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    decision_status: Mapped[str] = mapped_column(
        String(32),
        default=AgentDecisionStatus.MANUAL_REVIEW.value,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    ticket: Mapped[AfterSalesTicket] = relationship(back_populates="agent_decision")

    @property
    def validation(self) -> dict[str, Any]:
        return self.validation_json or {}


class RefundExecution(Base):
    __tablename__ = "refund_executions"
    __table_args__ = (
        CheckConstraint("amount > 0", name="valid_amount"),
        CheckConstraint("attempt_count >= 1", name="valid_attempt_count"),
        CheckConstraint(
            "status IN ('pending', 'success', 'failed')",
            name="valid_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey("after_sales_tickets.id", ondelete="CASCADE"),
        unique=True,
    )
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3), default="CNY", server_default="CNY")
    status: Mapped[str] = mapped_column(
        String(20),
        default=RefundExecutionStatus.PENDING.value,
        server_default=RefundExecutionStatus.PENDING.value,
    )
    attempt_count: Mapped[int] = mapped_column(default=1, server_default="1")
    provider: Mapped[str] = mapped_column(String(32), default="simulation")
    provider_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    executed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    ticket: Mapped[AfterSalesTicket] = relationship(back_populates="refund_execution")

    @property
    def ticket_no(self) -> str:
        return self.ticket.ticket_no


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(
            "status IN ('processing', 'indexed', 'failed')",
            name="valid_status",
        ),
        CheckConstraint(
            "category IN ('product', 'business_policy', 'support_sop')",
            name="valid_category",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    filename: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(255))
    source_type: Mapped[str] = mapped_column(String(20))
    sha256: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    version: Mapped[int] = mapped_column(default=1)
    category: Mapped[str] = mapped_column(
        String(32),
        default=KnowledgeCategory.BUSINESS_POLICY.value,
        server_default=KnowledgeCategory.BUSINESS_POLICY.value,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default=KnowledgeDocumentStatus.PROCESSING.value,
    )
    content_path: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    product: Mapped[Product | None] = relationship()
    chunks: Mapped[list[DocumentChunk]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
    )


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index", name="uq_document_chunk_index"),
        Index("ix_document_chunks_document_id_chunk_index", "document_id", "chunk_index"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"),
    )
    chunk_index: Mapped[int]
    page: Mapped[int | None] = mapped_column(nullable=True)
    heading: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content: Mapped[str] = mapped_column(Text)
    text_hash: Mapped[str] = mapped_column(String(64), index=True)
    vector_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    document: Mapped[Document] = relationship(back_populates="chunks")


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'started', 'success', 'failure')",
            name="valid_status",
        ),
        CheckConstraint(
            "category IN ('product', 'business_policy', 'support_sop')",
            name="valid_category",
        ),
        Index("ix_ingestion_jobs_status_created_at", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"),
        nullable=True,
    )
    filename: Mapped[str] = mapped_column(String(255))
    source_path: Mapped[str] = mapped_column(String(500))
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"),
        nullable=True,
    )
    category: Mapped[str] = mapped_column(
        String(32),
        default=KnowledgeCategory.BUSINESS_POLICY.value,
        server_default=KnowledgeCategory.BUSINESS_POLICY.value,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default=IngestionJobStatus.PENDING.value,
    )
    progress: Mapped[int] = mapped_column(default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class DiscountAuthorizationRule(Base):
    __tablename__ = "discount_authorization_rules"
    __table_args__ = (
        CheckConstraint("max_discount_rate > 0", name="valid_discount_rate"),
        CheckConstraint("max_discount_rate <= 1", name="valid_max_discount_rate"),
        CheckConstraint("max_discount_amount >= 0", name="valid_discount_amount"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    rule_code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120))
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    max_discount_rate: Mapped[Decimal] = mapped_column(Numeric(6, 4))
    max_discount_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    version: Mapped[int] = mapped_column(default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    product: Mapped[Product | None] = relationship()


class DiscountQuote(Base):
    __tablename__ = "discount_quotes"
    __table_args__ = (
        CheckConstraint("unit_price > 0", name="valid_unit_price"),
        CheckConstraint("discount_rate > 0", name="valid_discount_rate"),
        CheckConstraint("discount_rate <= 1", name="valid_max_discount_rate"),
        CheckConstraint("discount_amount > 0", name="valid_discount_amount"),
        CheckConstraint("final_price >= 0", name="valid_final_price"),
        Index("ix_discount_quotes_session_created_at", "session_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    quote_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("chat_sessions.id", ondelete="CASCADE"),
        index=True,
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        index=True,
    )
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"),
        index=True,
    )
    rule_id: Mapped[int] = mapped_column(
        ForeignKey("discount_authorization_rules.id", ondelete="RESTRICT"),
        index=True,
    )
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    discount_rate: Mapped[Decimal] = mapped_column(Numeric(6, 4))
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    final_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3), default="CNY", server_default="CNY")
    policy_citations_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class ConfigAuditLog(Base):
    __tablename__ = "config_audit_logs"
    __table_args__ = (Index("ix_config_audit_logs_entity_created_at", "entity_type", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    entity_type: Mapped[str] = mapped_column(String(64), index=True)
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(32))
    before_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    after_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
