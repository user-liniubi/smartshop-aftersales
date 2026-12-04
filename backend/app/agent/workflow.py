from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy.orm import sessionmaker

from backend.app.agent.graph_checkpoint import SqlAlchemyCheckpointSaver
from backend.app.agent.schemas import ConversationAction, IntentResult
from backend.app.core.exceptions import AppError
from backend.app.models import ChatMessage, HandoffSource, SenderType, SessionStatus
from backend.app.repositories.chat import add_message

if TYPE_CHECKING:
    from backend.app.agent.service import AfterSalesAgentService

logger = logging.getLogger(__name__)


class AgentWorkflowState(TypedDict, total=False):
    session_id: int
    user_id: int
    content: str
    user_message_id: int
    expected_control_version: int
    intent_result: dict[str, Any]
    action: str
    reply_text: str | None
    missing_slots: list[str]
    response: dict[str, Any]


class AgentWorkflow:
    """LangGraph runtime around the deterministic after-sales workflow."""

    def __init__(self, service: AfterSalesAgentService) -> None:
        bind = service.session.get_bind()
        checkpoint_factory = sessionmaker(
            bind=bind,
            expire_on_commit=False,
            autoflush=False,
        )
        self.service = service
        self.checkpointer = SqlAlchemyCheckpointSaver(checkpoint_factory)
        self.graph = self._build_graph().compile(checkpointer=self.checkpointer)

    async def run(
        self,
        *,
        session_id: int,
        user_id: int,
        content: str,
    ) -> dict[str, Any]:
        thread_id = f"chat:{session_id}"
        state = await self.graph.ainvoke(
            {
                "session_id": session_id,
                "user_id": user_id,
                "content": content,
                "action": "",
                "reply_text": None,
                "response": {},
            },
            {"configurable": {"thread_id": thread_id}},
        )
        return state["response"]

    def _build_graph(self) -> StateGraph[AgentWorkflowState]:
        graph = StateGraph(AgentWorkflowState)
        graph.add_node("prepare", self._prepare)
        graph.add_node("product", self._product)
        graph.add_node("progress", self._progress)
        graph.add_node("order", self._order)
        graph.add_node("policy", self._policy)
        graph.add_edge(START, "prepare")
        graph.add_conditional_edges(
            "prepare",
            self._route,
            {
                "respond": END,
                "product": "product",
                "progress": "progress",
                "order": "order",
                "policy": "policy",
            },
        )
        for node in ("product", "progress", "order", "policy"):
            graph.add_edge(node, END)
        return graph

    async def _prepare(self, state: AgentWorkflowState) -> AgentWorkflowState:
        session_id = state["session_id"]
        user_id = state["user_id"]
        content = state["content"]
        service = self.service
        started_at = time.perf_counter()
        chat_session = service._require_owned_session(
            session_id=session_id,
            user_id=user_id,
        )
        expected_control_version = chat_session.control_version
        user_message = add_message(
            service.session,
            session_id=chat_session.id,
            sender_type=SenderType.CONSUMER.value,
            content=content,
        )
        state["user_message_id"] = user_message.id
        state["expected_control_version"] = expected_control_version

        if chat_session.status in {
            SessionStatus.NEED_HUMAN.value,
            SessionStatus.HUMAN_ACTIVE.value,
            SessionStatus.CLOSED.value,
        }:
            response = service._waiting_for_agent_response(
                chat_session=chat_session,
                user_message=user_message,
            )
            return {**state, "response": response.model_dump(mode="json")}

        existing_slots = dict(chat_session.slots_json or {})
        intent_started_at = time.perf_counter()
        try:
            async with asyncio.timeout(service.settings.agent_total_timeout_seconds):
                intent_result = await service.intent_service.extract(
                    content=content,
                    existing_slots=existing_slots,
                )
            logger.info(
                "agent intent completed duration_ms=%.2f",
                (time.perf_counter() - intent_started_at) * 1000,
            )
        except TimeoutError:
            logger.warning("Intent request timeout session_id=%s", session_id)
            response = service._fail_to_handoff(
                chat_session=chat_session,
                user_message=user_message,
                reason="意图识别超时，需要人工客服继续处理",
                expected_control_version=expected_control_version,
            )
            return {**state, "response": response.model_dump(mode="json")}
        except AppError as exc:
            logger.warning(
                "Intent dependency failure session_id=%s error=%s",
                session_id,
                exc.code,
            )
            response = service._fail_to_handoff(
                chat_session=chat_session,
                user_message=user_message,
                reason=f"意图识别失败（{exc.code}），需要人工客服继续处理",
                expected_control_version=expected_control_version,
            )
            return {**state, "response": response.model_dump(mode="json")}

        if not service._control_allowed(
            chat_session,
            expected_control_version=expected_control_version,
        ):
            response = service._waiting_for_agent_response(
                chat_session=chat_session,
                user_message=user_message,
            )
            return {**state, "response": response.model_dump(mode="json")}

        intent_result = service._preserve_active_task(intent_result)
        order_resolution = service.order_context.resolve_for_turn(
            chat_session=chat_session,
            intent_result=intent_result,
            content=content,
        )
        chat_session, decision = service.orchestrator.apply(
            session=service.session,
            session_id=session_id,
            user_id=user_id,
            result=intent_result,
            order_selection_required=order_resolution.awaiting_selection,
            order_selection_prompt=order_resolution.prompt,
        )
        logger.info(
            "agent orchestration action=%s workflow=%s duration_ms=%.2f",
            decision.action.value,
            decision.workflow_state.value,
            (time.perf_counter() - started_at) * 1000,
        )

        if decision.reply_text:
            response = service._save_turn(
                chat_session=chat_session,
                user_message=user_message,
                answer=decision.reply_text,
                action=(
                    ConversationAction.SELECT_ORDER
                    if decision.action.value == "select_order"
                    else ConversationAction.ASK_MORE_INFO
                ),
                missing_slots=decision.missing_slots,
                expected_control_version=expected_control_version,
            )
            return {**state, "response": response.model_dump(mode="json")}

        if decision.action.value == "handoff":
            response = service._create_handoff_turn(
                chat_session=chat_session,
                user_message=user_message,
                reason="用户主动申请人工客服",
                source=HandoffSource.USER,
                expected_control_version=expected_control_version,
            )
            return {**state, "response": response.model_dump(mode="json")}

        return {
            **state,
            "intent_result": intent_result.model_dump(mode="json"),
            "action": decision.action.value,
            "reply_text": None,
            "missing_slots": decision.missing_slots,
            "response": {},
        }

    @staticmethod
    def _route(
        state: AgentWorkflowState,
    ) -> Literal["respond", "product", "progress", "order", "policy"]:
        if state.get("response"):
            return "respond"
        action = state.get("action")
        if action == "product_query":
            return "product"
        if action == "after_sales_progress":
            return "progress"
        if action == "query_order":
            return "order"
        return "policy"

    async def _product(self, state: AgentWorkflowState) -> AgentWorkflowState:
        return await self._execute_branch("product_query", state)

    async def _progress(self, state: AgentWorkflowState) -> AgentWorkflowState:
        return await self._execute_branch("after_sales_progress", state)

    async def _order(self, state: AgentWorkflowState) -> AgentWorkflowState:
        return await self._execute_branch("query_order", state)

    async def _policy(self, state: AgentWorkflowState) -> AgentWorkflowState:
        return await self._execute_branch("policy", state)

    async def _execute_branch(
        self,
        branch: str,
        state: AgentWorkflowState,
    ) -> AgentWorkflowState:
        service = self.service
        chat_session = service._require_owned_session(
            session_id=state["session_id"],
            user_id=state["user_id"],
        )
        user_message = service.session.get(ChatMessage, state["user_message_id"])
        if user_message is None:
            raise AppError(
                status_code=500,
                code="workflow_message_missing",
                message="工作流消息不存在",
            )
        intent_result = IntentResult.model_validate(state["intent_result"])
        expected_control_version = state["expected_control_version"]
        try:
            async with asyncio.timeout(service.settings.agent_total_timeout_seconds):
                if branch == "product_query":
                    response = await service._handle_product_task(
                        chat_session=chat_session,
                        user_message=user_message,
                        content=state["content"],
                        intent_result=intent_result,
                        expected_control_version=expected_control_version,
                    )
                elif branch == "after_sales_progress":
                    response = service._handle_after_sales_progress_task(
                        chat_session=chat_session,
                        user_message=user_message,
                        expected_control_version=expected_control_version,
                    )
                elif branch == "query_order":
                    response = await service._handle_order_task(
                        chat_session=chat_session,
                        user_message=user_message,
                        content=state["content"],
                        intent_result=intent_result,
                        expected_control_version=expected_control_version,
                    )
                else:
                    response = await service._handle_policy_task(
                        chat_session=chat_session,
                        user_message=user_message,
                        content=state["content"],
                        intent_result=intent_result,
                        expected_control_version=expected_control_version,
                    )
        except TimeoutError:
            logger.warning("Agent request timeout session_id=%s", state["session_id"])
            response = service._fail_to_handoff(
                chat_session=chat_session,
                user_message=user_message,
                reason="AI 服务超时，需要人工客服继续处理",
                expected_control_version=expected_control_version,
            )
        except AppError as exc:
            logger.warning(
                "Agent dependency failure session_id=%s error=%s",
                state["session_id"],
                exc.code,
            )
            response = service._fail_to_handoff(
                chat_session=chat_session,
                user_message=user_message,
                reason=f"AI 处理失败（{exc.code}），需要人工客服继续处理",
                expected_control_version=expected_control_version,
            )
        except Exception:
            logger.exception("Unexpected agent failure session_id=%s", state["session_id"])
            response = service._fail_to_handoff(
                chat_session=chat_session,
                user_message=user_message,
                reason="AI 处理出现异常，需要人工客服继续处理",
                expected_control_version=expected_control_version,
            )
        return {**state, "response": response.model_dump(mode="json")}
