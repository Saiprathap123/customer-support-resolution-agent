"""Dependency-free workflow correlation, shared by persistence and optional trace export."""

from hashlib import sha256
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class WorkflowTrace(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    run_id: UUID
    tenant_id: UUID
    ticket_id: UUID
    trace_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]

    @property
    def session_id(self) -> str:
        return str(self.run_id)

    @property
    def metadata(self) -> dict[str, str]:
        # Allowlist identifiers; never accept a whole ticket, token or customer object.
        return {name: str(getattr(self, name)) for name in ("run_id", "tenant_id", "ticket_id")}


def workflow_trace(run_id: UUID, tenant_id: UUID, ticket_id: UUID) -> WorkflowTrace:
    trace_id = sha256(f"support-resolution:{tenant_id}:{run_id}".encode()).hexdigest()[:32]
    return WorkflowTrace(run_id=run_id, tenant_id=tenant_id, ticket_id=ticket_id, trace_id=trace_id)
