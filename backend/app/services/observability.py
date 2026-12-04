from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Literal

from opentelemetry import trace
from prometheus_client import Counter, Histogram

from backend.app.core.config import get_settings

logger = logging.getLogger(__name__)

AGENT_REQUESTS = Counter(
    "smartshop_agent_requests_total",
    "Agent conversation turns",
    ("action", "workflow"),
)
SKILL_INVOCATIONS = Counter(
    "smartshop_skill_invocations_total",
    "Skill executions",
    ("skill", "version", "risk", "status"),
)
RAG_RETRIEVALS = Counter(
    "smartshop_rag_retrievals_total",
    "RAG retrievals",
    ("grounded", "mode"),
)
LLM_REQUESTS = Counter(
    "smartshop_llm_requests_total",
    "LLM requests",
    ("operation", "model", "status"),
)
RETRIEVAL_LATENCY = Histogram(
    "smartshop_rag_retrieval_duration_seconds",
    "RAG retrieval latency",
    ("mode",),
)


@dataclass
class SpanHandle:
    _langfuse_span: Any = None
    _otel_span: Any = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def update(
        self,
        *,
        output: Any = None,
        metadata: dict[str, Any] | None = None,
        level: Literal["DEBUG", "DEFAULT", "WARNING", "ERROR"] | None = None,
        status_message: str | None = None,
    ) -> None:
        if level is not None:
            self.metadata["level"] = level
        if status_message is not None:
            self.metadata["status_message"] = status_message
        if metadata:
            self.metadata.update(metadata)
        if self._langfuse_span is not None:
            self._langfuse_span.update(
                output=output,
                metadata=self.metadata,
                level=level,
                status_message=status_message,
            )
        if self._otel_span is not None:
            if level == "ERROR":
                self._otel_span.set_status(trace.Status(trace.StatusCode.ERROR))
            if status_message:
                self._otel_span.set_attribute("smartshop.status_message", status_message)
            for key, value in self.metadata.items():
                if isinstance(value, (str, bool, int, float)):
                    self._otel_span.set_attribute(key, value)


class Observability:
    """Optional Langfuse tracing plus always-available OpenTelemetry spans."""

    def __init__(self) -> None:
        settings = get_settings()
        self._tracer = trace.get_tracer("smartshop.ai")
        self._langfuse = None
        if settings.langfuse_public_key and settings.langfuse_secret_key:
            try:
                from langfuse import Langfuse

                self._langfuse = Langfuse(
                    public_key=settings.langfuse_public_key,
                    secret_key=settings.langfuse_secret_key,
                    host=settings.langfuse_host,
                    environment=settings.app_env,
                    release="1.1.0",
                    tracing_enabled=True,
                )
            except Exception:
                logger.exception("Langfuse initialization failed; tracing disabled")

    @contextmanager
    def span(
        self,
        *,
        name: str,
        as_type: Literal[
            "span",
            "agent",
            "tool",
            "chain",
            "retriever",
            "generation",
            "embedding",
        ] = "span",
        input: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[SpanHandle]:
        safe_metadata = metadata or {}
        with ExitStack() as stack:
            otel_span = stack.enter_context(
                self._tracer.start_as_current_span(
                    name,
                    attributes={
                        key: value
                        for key, value in safe_metadata.items()
                        if isinstance(value, (str, bool, int, float))
                    },
                )
            )
            langfuse_span = None
            if self._langfuse is not None:
                langfuse_span = stack.enter_context(
                    self._langfuse.start_as_current_observation(
                        name=name,
                        as_type=as_type,
                        input=input,
                        metadata=safe_metadata,
                    )
                )
            yield SpanHandle(
                _langfuse_span=langfuse_span,
                _otel_span=otel_span,
                metadata=dict(safe_metadata),
            )

    def flush(self) -> None:
        if self._langfuse is not None:
            self._langfuse.flush()

    def shutdown(self) -> None:
        if self._langfuse is not None:
            self._langfuse.shutdown()


@lru_cache
def get_observability() -> Observability:
    return Observability()


@contextmanager
def observe_span(
    *,
    name: str,
    as_type: Literal[
        "span",
        "agent",
        "tool",
        "chain",
        "retriever",
        "generation",
        "embedding",
    ] = "span",
    input: Any = None,
    metadata: dict[str, Any] | None = None,
) -> Iterator[SpanHandle]:
    with get_observability().span(
        name=name,
        as_type=as_type,
        input=input,
        metadata=metadata,
    ) as span:
        yield span
