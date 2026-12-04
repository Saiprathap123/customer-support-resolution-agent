"""Native LangGraph checkpoints with plain JSON and short fenced SQL transactions.

Only the sequential outer graph uses this adapter. No arbitrary namespaces, filters,
Python object deserialization, editing, time travel or graph-history API is exposed.
"""

import asyncio
import json
from collections.abc import Callable, Sequence
from typing import Any
from uuid import UUID

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
)
from pydantic_core import to_jsonable_python
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AgentCheckpoint, AgentRun
from app.services.agent_handoff import HandoffConflict


def plain(value: Any) -> Any:
    encoded = json.dumps(to_jsonable_python(value), allow_nan=False)
    if len(encoded.encode()) > 262144:
        raise HandoffConflict("CHECKPOINT_TOO_LARGE")
    return json.loads(encoded)


class PostgresCheckpoints(BaseCheckpointSaver):
    def __init__(self, sessions: Callable[[], Session], tenant_id: UUID, run_id: UUID, token: UUID):
        super().__init__()
        self.sessions, self.tenant_id, self.run_id, self.token = sessions, tenant_id, run_id, token

    def _config(self, checkpoint_id: str) -> RunnableConfig:
        return {
            "configurable": {
                "thread_id": str(self.run_id),
                "checkpoint_ns": "",
                "checkpoint_id": checkpoint_id,
            }
        }

    def _check(self, config: RunnableConfig) -> None:
        value = config["configurable"]
        if value["thread_id"] != str(self.run_id) or value.get("checkpoint_ns", ""):
            raise HandoffConflict("CHECKPOINT_SCOPE_INVALID")

    def _fence(self, db: Session) -> AgentRun:
        row = db.scalar(
            select(AgentRun)
            .where(AgentRun.id == self.run_id, AgentRun.tenant_id == self.tenant_id)
            .with_for_update()
        )
        if row is None or row.lease_token != self.token or row.status != "running":
            raise HandoffConflict("AGENT_LEASE_LOST")
        return row

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        self._check(config)
        with self.sessions() as db:
            statement = select(AgentCheckpoint).where(
                AgentCheckpoint.tenant_id == self.tenant_id,
                AgentCheckpoint.run_id == self.run_id,
            )
            checkpoint_id = config["configurable"].get("checkpoint_id")
            if checkpoint_id:
                statement = statement.where(AgentCheckpoint.checkpoint_id == checkpoint_id)
            row = db.scalar(statement.order_by(AgentCheckpoint.checkpoint_id.desc()).limit(1))
            if row is None:
                return None
            return CheckpointTuple(
                config=self._config(row.checkpoint_id),
                checkpoint=row.checkpoint,
                metadata=row.info_snapshot,
                parent_config=self._config(row.parent_id) if row.parent_id else None,
                pending_writes=[
                    (w[0], w[2], w[3]) for w in sorted(row.writes, key=lambda w: (w[4], w[0], w[1]))
                ],
            )

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        self._check(config)
        with self.sessions() as db, db.begin():
            self._fence(db)
            db.add(
                AgentCheckpoint(
                    tenant_id=self.tenant_id,
                    run_id=self.run_id,
                    checkpoint_id=checkpoint["id"],
                    parent_id=config["configurable"].get("checkpoint_id"),
                    checkpoint=plain(checkpoint),
                    info_snapshot=plain(metadata),
                    writes=[],
                )
            )
        return self._config(checkpoint["id"])

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        self._check(config)
        with self.sessions() as db, db.begin():
            run = self._fence(db)
            row = db.scalar(
                select(AgentCheckpoint)
                .where(
                    AgentCheckpoint.tenant_id == self.tenant_id,
                    AgentCheckpoint.run_id == self.run_id,
                    AgentCheckpoint.checkpoint_id == config["configurable"]["checkpoint_id"],
                )
                .with_for_update()
            )
            saved = {(w[0], w[1]): w for w in row.writes}
            for index, (channel, value) in enumerate(writes):
                index = WRITES_IDX_MAP.get(channel, index)
                key = (task_id, index)
                if key not in saved or index < 0:
                    saved[key] = [task_id, index, channel, plain(value), task_path]
            row.writes = list(saved.values())
            # A model phase is recoverable only after its complete output is durable.
            if {c for c, _ in writes} >= {"decision", "searches", "generations"}:
                run.model_inflight = False

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return await asyncio.to_thread(self.get_tuple, config)

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return await asyncio.to_thread(self.put, config, checkpoint, metadata, new_versions)

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        await asyncio.to_thread(self.put_writes, config, writes, task_id, task_path)
