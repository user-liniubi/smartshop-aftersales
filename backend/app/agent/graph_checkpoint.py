from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Sequence
from typing import Any

from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    RunnableConfig,
    get_checkpoint_id,
    get_checkpoint_metadata,
    writes_sort_key,
)
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.models import (
    GraphCheckpoint,
    GraphCheckpointBlob,
    GraphCheckpointWrite,
)


class SqlAlchemyCheckpointSaver(BaseCheckpointSaver[str]):
    """Persist LangGraph channel state in the application's SQL database."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        super().__init__()
        self._session_factory = session_factory

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        thread_id, checkpoint_ns, requested_id = _config_values(config)
        with self._session_factory() as session:
            statement = select(GraphCheckpoint).where(
                GraphCheckpoint.thread_id == thread_id,
                GraphCheckpoint.checkpoint_ns == checkpoint_ns,
            )
            if requested_id:
                statement = statement.where(GraphCheckpoint.checkpoint_id == requested_id)
            else:
                statement = statement.order_by(GraphCheckpoint.checkpoint_id.desc())
            row = session.scalar(statement)
            if row is None:
                return None
            return self._to_tuple(session, row)

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        with self._session_factory() as session:
            statement = select(GraphCheckpoint).order_by(GraphCheckpoint.checkpoint_id.desc())
            if config is not None:
                thread_id = config["configurable"]["thread_id"]
                checkpoint_ns = config["configurable"].get("checkpoint_ns")
                statement = statement.where(GraphCheckpoint.thread_id == thread_id)
                if checkpoint_ns is not None:
                    statement = statement.where(GraphCheckpoint.checkpoint_ns == checkpoint_ns)
            before_id = get_checkpoint_id(before) if before else None
            remaining = limit
            for row in session.scalars(statement):
                if before_id and row.checkpoint_id >= before_id:
                    continue
                metadata = self.serde.loads_typed((row.metadata_data_type, row.metadata_data))
                if filter and not all(metadata.get(key) == value for key, value in filter.items()):
                    continue
                yield self._to_tuple(session, row)
                if remaining is not None:
                    remaining -= 1
                    if remaining <= 0:
                        break

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        thread_id, checkpoint_ns, _ = _config_values(config)
        checkpoint_data = dict(checkpoint)
        channel_values = checkpoint_data.pop("channel_values", {})
        checkpoint_type, checkpoint_bytes = self.serde.dumps_typed(checkpoint_data)
        metadata_payload = get_checkpoint_metadata(config, metadata)
        metadata_type, metadata_bytes = self.serde.dumps_typed(metadata_payload)
        with self._session_factory() as session:
            for channel, version in new_versions.items():
                serialized = (
                    self.serde.dumps_typed(channel_values[channel])
                    if channel in channel_values
                    else ("empty", b"")
                )
                session.merge(
                    GraphCheckpointBlob(
                        thread_id=thread_id,
                        checkpoint_ns=checkpoint_ns,
                        channel=channel,
                        version=str(version),
                        type_name=serialized[0],
                        data=serialized[1],
                    )
                )
            session.merge(
                GraphCheckpoint(
                    thread_id=thread_id,
                    checkpoint_ns=checkpoint_ns,
                    checkpoint_id=checkpoint["id"],
                    parent_checkpoint_id=config["configurable"].get("checkpoint_id"),
                    checkpoint_data_type=checkpoint_type,
                    checkpoint_data=checkpoint_bytes,
                    metadata_data_type=metadata_type,
                    metadata_data=metadata_bytes,
                )
            )
            session.commit()
        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint["id"],
            }
        }

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        thread_id, checkpoint_ns, checkpoint_id = _config_values(config)
        if not checkpoint_id:
            raise ValueError("checkpoint_id is required for checkpoint writes")
        with self._session_factory() as session:
            for index, (channel, value) in enumerate(writes):
                write_index = WRITES_IDX_MAP.get(channel, index)
                existing = session.get(
                    GraphCheckpointWrite,
                    (thread_id, checkpoint_ns, checkpoint_id, task_id, write_index),
                )
                if existing is not None and write_index >= 0:
                    continue
                type_name, data = self.serde.dumps_typed(value)
                session.merge(
                    GraphCheckpointWrite(
                        thread_id=thread_id,
                        checkpoint_ns=checkpoint_ns,
                        checkpoint_id=checkpoint_id,
                        task_id=task_id,
                        write_index=write_index,
                        task_path=task_path,
                        channel=channel,
                        type_name=type_name,
                        data=data,
                    )
                )
            session.commit()

    def delete_thread(self, thread_id: str) -> None:
        with self._session_factory() as session:
            session.execute(
                delete(GraphCheckpointWrite).where(GraphCheckpointWrite.thread_id == thread_id)
            )
            session.execute(
                delete(GraphCheckpointBlob).where(GraphCheckpointBlob.thread_id == thread_id)
            )
            session.execute(delete(GraphCheckpoint).where(GraphCheckpoint.thread_id == thread_id))
            session.commit()

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return self.get_tuple(config)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        for checkpoint in self.list(
            config,
            filter=filter,
            before=before,
            limit=limit,
        ):
            yield checkpoint

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return self.put(config, checkpoint, metadata, new_versions)

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        self.put_writes(config, writes, task_id, task_path)

    async def adelete_thread(self, thread_id: str) -> None:
        self.delete_thread(thread_id)

    def _to_tuple(
        self,
        session: Session,
        row: GraphCheckpoint,
    ) -> CheckpointTuple:
        checkpoint = self.serde.loads_typed((row.checkpoint_data_type, row.checkpoint_data))
        values: dict[str, Any] = {}
        for channel, version in checkpoint.get("channel_versions", {}).items():
            blob = session.get(
                GraphCheckpointBlob,
                (row.thread_id, row.checkpoint_ns, channel, str(version)),
            )
            if blob is not None and blob.type_name != "empty":
                values[channel] = self.serde.loads_typed((blob.type_name, blob.data))
        checkpoint["channel_values"] = values

        writes = list(
            session.scalars(
                select(GraphCheckpointWrite).where(
                    GraphCheckpointWrite.thread_id == row.thread_id,
                    GraphCheckpointWrite.checkpoint_ns == row.checkpoint_ns,
                    GraphCheckpointWrite.checkpoint_id == row.checkpoint_id,
                )
            )
        )
        writes.sort(
            key=lambda write: writes_sort_key(
                write.task_path,
                write.task_id,
                write.write_index,
            )
        )
        pending_writes = [
            (
                write.task_id,
                write.channel,
                self.serde.loads_typed((write.type_name, write.data)),
            )
            for write in writes
        ]
        parent_config = (
            {
                "configurable": {
                    "thread_id": row.thread_id,
                    "checkpoint_ns": row.checkpoint_ns,
                    "checkpoint_id": row.parent_checkpoint_id,
                }
            }
            if row.parent_checkpoint_id
            else None
        )
        return CheckpointTuple(
            config={
                "configurable": {
                    "thread_id": row.thread_id,
                    "checkpoint_ns": row.checkpoint_ns,
                    "checkpoint_id": row.checkpoint_id,
                }
            },
            checkpoint=checkpoint,
            metadata=self.serde.loads_typed((row.metadata_data_type, row.metadata_data)),
            pending_writes=pending_writes,
            parent_config=parent_config,
        )


def _config_values(config: RunnableConfig) -> tuple[str, str, str | None]:
    configurable = config["configurable"]
    return (
        str(configurable["thread_id"]),
        str(configurable.get("checkpoint_ns", "")),
        get_checkpoint_id(config),
    )
