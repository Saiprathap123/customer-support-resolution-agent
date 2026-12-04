"""Durable analysis ownership, worker fencing and conservative recovery."""

import asyncio
import logging
from collections.abc import Callable
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from typing import Literal
from uuid import UUID, uuid4, uuid5

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.agents.checkpoints import PostgresCheckpoints
from app.agents.contracts import AnalysisBudget, AnalysisResult
from app.agents.model import PROMPT_VERSION
from app.agents.workflow import run_analysis
from app.auth.access import AccessDenied, resolve_access
from app.db.models import AccessRole, AgentRun
from app.harness.gateway import GroqGateway
from app.harness.runtime import AgentHarness
from app.observability.context import workflow_trace
from app.schemas.eligibility import Evidence, Timestamp
from app.services.agent_handoff import HandoffConflict
from app.services.refund_facts import digest
from app.services.tickets import TicketNotFound, get_ticket

NAMESPACE = UUID("8de687b6-02c4-40b1-9f1b-d00d57c92319")
logger = logging.getLogger(__name__)


class AgentRunView(Evidence):
    id: UUID
    ticket_id: UUID
    status: Literal["running", "completed", "blocked"]
    reason_code: str | None
    trace_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    result: AnalysisResult | None
    expires_at: Timestamp
    lease_expires_at: Timestamp | None
    model_inflight: bool
    budget: AnalysisBudget


def _view(row: AgentRun) -> AgentRunView:
    return AgentRunView(
        id=row.id,
        ticket_id=row.ticket_id,
        status=row.status,
        reason_code=row.reason_code,
        trace_id=row.trace_id,
        result=AnalysisResult.model_validate(row.result) if row.result else None,
        expires_at=row.expires_at,
        lease_expires_at=row.lease_expires_at,
        model_inflight=row.model_inflight,
        budget=AnalysisBudget(
            **{
                k: row.budget.get(k, 0)
                for k in ("steps", "model_calls", "reserved_tokens", "reserved_cost_microusd")
            }
        ),
    )


def inspect_run(harness: AgentHarness, run_id: UUID) -> AgentRunView:
    with harness.session_factory() as db:
        access = resolve_access(db, harness.identity)
        row = db.scalar(
            select(AgentRun).where(AgentRun.id == run_id, AgentRun.tenant_id == access.tenant_id)
        )
        if row is None:
            raise TicketNotFound()
        get_ticket(db, harness.identity, row.ticket_id)
        return _view(row)


def _claim(
    harness: AgentHarness, ticket_id: UUID, request_id: UUID
) -> tuple[AgentRunView, tuple[UUID, UUID] | None]:
    now = datetime.now(UTC)
    configuration = harness.config.model_dump(mode="json")
    configuration["allowed_tools"] = sorted(harness.config.allowed_tools)
    fingerprint = digest(
        {
            "graph": "support-analysis-v2",
            "prompt": PROMPT_VERSION,
            "config": configuration,
            "model": harness.model_fingerprint,
            "packages": {
                name: version(name) for name in ("langchain", "langgraph", "langgraph-checkpoint")
            },
        }
    )
    with harness.session_factory() as db, db.begin():
        access = resolve_access(db, harness.identity)
        if access.role not in (AccessRole.CUSTOMER, AccessRole.SUPPORT):
            raise AccessDenied()
        get_ticket(db, harness.identity, ticket_id)
        run_id = uuid5(
            NAMESPACE, f"{access.tenant_id}:{access.binding_id}:{ticket_id}:{request_id}"
        )
        db.execute(
            insert(AgentRun)
            .values(
                id=run_id,
                tenant_id=access.tenant_id,
                ticket_id=ticket_id,
                initiating_binding_id=access.binding_id,
                request_id=request_id,
                status="running",
                config_hash=fingerprint,
                trace_id=workflow_trace(run_id, access.tenant_id, ticket_id).trace_id,
                expires_at=now + timedelta(hours=24),
                budget={},
                elapsed_ms=0,
                model_inflight=False,
            )
            .on_conflict_do_nothing(index_elements=[AgentRun.id])
        )
        row = db.scalar(
            select(AgentRun)
            .where(AgentRun.id == run_id, AgentRun.tenant_id == access.tenant_id)
            .with_for_update()
        )
        if row.status != "running":
            return _view(row), None
        if row.lease_token and row.lease_expires_at > now:
            raise HandoffConflict("AGENT_RUN_BUSY", retryable=True)
        reason = (
            "AGENT_RUN_EXPIRED"
            if row.expires_at <= now
            else "AGENT_CONFIGURATION_CHANGED"
            if row.config_hash != fingerprint
            else "MODEL_OUTCOME_UNCERTAIN"
            if row.model_inflight
            else None
        )
        if reason:
            row.status, row.reason_code = "blocked", reason
            row.lease_token, row.lease_expires_at = None, None
            return _view(row), None
        row.lease_token, row.lease_expires_at = uuid4(), now + timedelta(seconds=180)
        budget = harness.budget
        for key in ("steps", "model_calls", "reserved_tokens", "reserved_cost_microusd"):
            setattr(budget, key, row.budget.get(key, 0))
        budget.started = budget.clock() - row.elapsed_ms / 1000
        return _view(row), (access.tenant_id, row.lease_token)


def _journal(harness: AgentHarness, saver: PostgresCheckpoints, *, inflight: bool = False) -> None:
    budget = harness.budget
    with harness.session_factory() as db, db.begin():
        row = saver._fence(db)
        row.budget = {
            k: getattr(budget, k)
            for k in ("steps", "model_calls", "reserved_tokens", "reserved_cost_microusd")
        }
        row.elapsed_ms = max(row.elapsed_ms, int((budget.clock() - budget.started) * 1000))
        if inflight:
            row.model_inflight = True


def _finish(
    harness: AgentHarness, saver: PostgresCheckpoints, result: AnalysisResult
) -> AgentRunView:
    with harness.session_factory() as db, db.begin():
        # Reauthorization is mandatory even when finishing an escalated analysis.
        get_ticket(db, harness.identity, result.ticket_id)
        row = saver._fence(db)
        access = resolve_access(db, harness.identity)
        if access.binding_id != row.initiating_binding_id or access.role not in (
            AccessRole.CUSTOMER,
            AccessRole.SUPPORT,
        ):
            raise AccessDenied()
        row.result = result.model_copy(update={"analysis_id": row.id}).model_dump(mode="json")
        row.status, row.reason_code = "completed", result.reason_code
        row.lease_token, row.lease_expires_at, row.model_inflight = None, None, False
        return _view(row)


def _release(harness: AgentHarness, saver: PostgresCheckpoints) -> None:
    with harness.session_factory() as db, db.begin():
        row = db.scalar(
            select(AgentRun)
            .where(AgentRun.id == saver.run_id, AgentRun.tenant_id == saver.tenant_id)
            .with_for_update()
        )
        if row and row.lease_token == saver.token:
            row.lease_token, row.lease_expires_at = None, None


async def execute_run(
    harness: AgentHarness,
    ticket_id: UUID,
    request_id: UUID,
    gateway_factory: Callable[[], GroqGateway],
) -> AgentRunView:
    view, claim = await asyncio.to_thread(_claim, harness, ticket_id, request_id)
    if claim is None:
        return view
    tenant_id, token = claim
    saver = PostgresCheckpoints(harness.session_factory, tenant_id, view.id, token)
    try:
        harness.trace = (
            harness.trace_factory(workflow_trace(view.id, tenant_id, ticket_id))
            if harness.trace_factory
            else None
        )
    except Exception:
        logger.warning("agent_trace_initialization_failed run_id=%s", view.id)
        harness.trace = None
    harness.budget.on_change = lambda: _journal(harness, saver)
    try:
        with harness.trace.span("analysis.run", "span") if harness.trace else nullcontext():
            result = await run_analysis(
                harness,
                ticket_id,
                gateway_factory,
                checkpointer=saver,
                thread_id=view.id,
                before_agent=lambda: _journal(harness, saver, inflight=True),
            )
            if harness.trace:
                harness.trace.outcome(result.reason_code, result.status)
        return await asyncio.to_thread(_finish, harness, saver, result)
    finally:
        harness.budget.on_change = None
        await asyncio.to_thread(_release, harness, saver)
        if harness.trace:
            await harness.trace.export()


def _resume_arguments(harness: AgentHarness, run_id: UUID) -> tuple[UUID, UUID]:
    with harness.session_factory() as db:
        access = resolve_access(db, harness.identity)
        row = db.scalar(
            select(AgentRun).where(
                AgentRun.id == run_id,
                AgentRun.tenant_id == access.tenant_id,
                AgentRun.initiating_binding_id == access.binding_id,
            )
        )
        if row is None:
            raise TicketNotFound()
        return row.ticket_id, row.request_id


async def resume_run(
    harness: AgentHarness, run_id: UUID, gateway_factory: Callable[[], GroqGateway]
) -> AgentRunView:
    ticket_id, request_id = await asyncio.to_thread(_resume_arguments, harness, run_id)
    return await execute_run(harness, ticket_id, request_id, gateway_factory)
