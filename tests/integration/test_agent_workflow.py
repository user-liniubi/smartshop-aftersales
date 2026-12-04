from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import func, select

from backend.app.agent.graph_checkpoint import SqlAlchemyCheckpointSaver
from backend.app.core.config import Settings
from backend.app.db.session import Database
from backend.app.models import Base, GraphCheckpoint


class CounterState(TypedDict):
    value: int


def test_langgraph_checkpoint_survives_saver_instance_recreation():
    database = Database("sqlite+pysqlite:///:memory:")
    with database.engine.begin() as connection:
        Base.metadata.create_all(connection)

    def increment(state: CounterState) -> CounterState:
        return {"value": state["value"] + 1}

    first_saver = SqlAlchemyCheckpointSaver(database.session_factory)
    first_graph = StateGraph(CounterState)
    first_graph.add_node("increment", increment)
    first_graph.add_edge(START, "increment")
    first_graph.add_edge("increment", END)
    compiled = first_graph.compile(checkpointer=first_saver)
    config = {"configurable": {"thread_id": "test-thread"}}

    compiled.invoke({"value": 1}, config)
    second_saver = SqlAlchemyCheckpointSaver(database.session_factory)
    checkpoint = second_saver.get_tuple(config)

    with database.session_factory() as session:
        checkpoint_count = session.scalar(select(func.count()).select_from(GraphCheckpoint))

    assert checkpoint is not None
    assert checkpoint.checkpoint["channel_values"]["value"] == 2
    assert checkpoint_count is not None
    assert checkpoint_count >= 1
    database.dispose()


def test_agent_workflow_settings_have_safe_hybrid_defaults():
    settings = Settings(_env_file=None)

    assert settings.rag_hybrid_enabled is True
    assert settings.rag_reranker_enabled is False
    assert settings.deepseek_max_retries >= 0
