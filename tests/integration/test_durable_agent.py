import asyncio
from uuid import uuid4

import pytest

from app.services.agent_runs import execute_run, inspect_run, resume_run
from tests.integration.test_agent_analysis import runner

pytestmark = pytest.mark.postgres


def test_completed_run_survives_new_runtime_and_replays_without_model(committed_assessment_case):
    case = committed_assessment_case
    request_id = uuid4()
    harness, factory, calls = runner(case)
    first = asyncio.run(execute_run(harness, case.ticket_id, request_id, factory))
    assert first.status == "completed" and first.result.recommendation == "request_approval"
    assert len(calls) == 4
    new, new_factory, new_calls = runner(case)
    replay = asyncio.run(execute_run(new, case.ticket_id, request_id, new_factory))
    assert replay == first and not new_calls
    saved = inspect_run(new, first.id)
    assert saved == first


@pytest.mark.parametrize("phase", ["eligibility", "validate"])
def test_restart_resumes_saved_phases_without_repeating_model(
    committed_assessment_case, monkeypatch, phase
):
    from app.agents.workflow import AnalysisWorkflow

    case = committed_assessment_case
    original = getattr(AnalysisWorkflow, phase)

    async def interrupted(self, state):
        raise RuntimeError("simulated process interruption")

    monkeypatch.setattr(AnalysisWorkflow, phase, interrupted)
    harness, factory, calls = runner(case)
    request_id = uuid4()
    with pytest.raises(RuntimeError, match="simulated process interruption"):
        asyncio.run(execute_run(harness, case.ticket_id, request_id, factory))
    assert len(calls) == (4 if phase == "validate" else 0)
    consumed = harness.budget.steps
    monkeypatch.setattr(AnalysisWorkflow, phase, original)
    fresh, new_factory, new_calls = runner(case)
    resumed = asyncio.run(execute_run(fresh, case.ticket_id, request_id, new_factory))
    assert resumed.status == "completed" and resumed.result.recommendation == "request_approval"
    assert len(new_calls) == (0 if phase == "validate" else 4)
    assert resumed.result.budget.steps >= consumed and resumed.result.budget.model_calls == 4


def test_uncertain_model_phase_is_not_replayed(committed_assessment_case, monkeypatch):
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.db.models import AgentRun
    from app.harness.gateway import GroqGateway

    case = committed_assessment_case

    original = GroqGateway.generate

    async def crash(self, *args, **kwargs):
        await original(self, *args, **kwargs)
        raise RuntimeError("lost response")

    monkeypatch.setattr(GroqGateway, "generate", crash)
    harness, factory, calls = runner(case)
    with pytest.raises(RuntimeError, match="lost response"):
        asyncio.run(execute_run(harness, case.ticket_id, uuid4(), factory))
    assert len(calls) == 1 and harness.budget.model_calls == 1
    monkeypatch.setattr(GroqGateway, "generate", original)
    with Session(case.engine) as db:
        run_id = db.scalar(select(AgentRun.id))
    fresh, new_factory, new_calls = runner(case)
    result = asyncio.run(resume_run(fresh, run_id, new_factory))
    assert result.status == "blocked" and result.reason_code == "MODEL_OUTCOME_UNCERTAIN"
    assert not new_calls


def test_competing_claims_have_one_fenced_owner(committed_assessment_case):
    from concurrent.futures import ThreadPoolExecutor

    from app.services.agent_handoff import HandoffConflict
    from app.services.agent_runs import _claim

    case = committed_assessment_case
    request_id = uuid4()

    def claim():
        harness, _, _ = runner(case)
        try:
            return _claim(harness, case.ticket_id, request_id)
        except HandoffConflict as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: claim(), range(2)))
    assert sum(isinstance(r, HandoffConflict) and r.code == "AGENT_RUN_BUSY" for r in results) == 1
    assert sum(isinstance(r, tuple) and r[1] is not None for r in results) == 1


def test_tracing_failure_does_not_change_result_or_leak_content(committed_assessment_case):
    import json

    import httpx

    from app.config import Settings
    from app.observability.langfuse import AgentTrace

    case = committed_assessment_case
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://u:p@localhost/test",
        langfuse_enabled=True,
        langfuse_public_key="pk-test",
        langfuse_secret_key="sk-test",
    )
    sent = []

    def export(request):
        assert case.engine.pool.checkedout() == 0
        sent.append(json.loads(request.content))
        return httpx.Response(503)

    harness, factory, calls = runner(case)
    harness.trace_factory = lambda context: AgentTrace(
        settings, context, transport=httpx.MockTransport(export)
    )
    result = asyncio.run(execute_run(harness, case.ticket_id, uuid4(), factory))
    assert result.status == "completed" and len(calls) == 4 and len(sent) == 1
    spans = sent[0]["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert sum(s["name"] == "model.generate" for s in spans) == 4
    assert sum(s["name"] == "policy.search" for s in spans) == 3
    encoded = json.dumps(sent)
    assert "complaint" not in encoded and "249900" not in encoded and "sk-test" not in encoded


def test_failed_trace_initialization_is_also_optional(committed_assessment_case):
    case = committed_assessment_case
    harness, factory, _ = runner(case)

    def broken(context):
        raise RuntimeError("bad exporter")

    harness.trace_factory = broken
    result = asyncio.run(execute_run(harness, case.ticket_id, uuid4(), factory))
    assert result.status == "completed"


def test_reclaimed_lease_rejects_old_worker_writes(committed_assessment_case):
    from datetime import UTC, datetime, timedelta

    from sqlalchemy.orm import Session

    from app.agents.checkpoints import PostgresCheckpoints
    from app.db.models import AgentRun
    from app.services.agent_handoff import HandoffConflict
    from app.services.agent_runs import _claim, _journal

    case = committed_assessment_case
    request_id = uuid4()
    old, _, _ = runner(case)
    view, (tenant, token) = _claim(old, case.ticket_id, request_id)
    saver = PostgresCheckpoints(old.session_factory, tenant, view.id, token)
    with Session(case.engine) as db, db.begin():
        db.get(AgentRun, view.id).lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    new, _, _ = runner(case)
    _, claim = _claim(new, case.ticket_id, request_id)
    assert claim[1] != token
    with pytest.raises(HandoffConflict, match="AGENT_LEASE_LOST"):
        _journal(old, saver)


def test_validation_resumes_in_a_separate_python_process(committed_assessment_case, monkeypatch):
    import json
    import os
    import subprocess
    import sys

    from sqlalchemy import select, text
    from sqlalchemy.orm import Session

    from app.agents.workflow import AnalysisWorkflow
    from app.db.models import AgentRun

    case = committed_assessment_case

    async def interrupted(self, state):
        raise RuntimeError("process stopped before validation")

    monkeypatch.setattr(AnalysisWorkflow, "validate", interrupted)
    harness, factory, _ = runner(case)
    with pytest.raises(RuntimeError, match="process stopped before validation"):
        asyncio.run(execute_run(harness, case.ticket_id, uuid4(), factory))
    with Session(case.engine) as db:
        run_id = db.scalar(select(AgentRun.id))
        schema = db.scalar(text("SELECT current_schema()"))
    environment = {
        **os.environ,
        "PYTHONHASHSEED": "42",
        "RECOVERY_TEST_URL": case.engine.url.render_as_string(hide_password=False),
        "RECOVERY_TEST_SCHEMA": schema,
        "RECOVERY_TEST_RUN": str(run_id),
        "RECOVERY_TEST_IDENTITY": case.identity.model_dump_json(),
        "RECOVERY_TEST_TICKET": str(case.ticket_id),
    }
    program = """
import asyncio, json, os
from types import SimpleNamespace
from uuid import UUID
from sqlalchemy import create_engine
from app.auth.tokens import Identity
from app.services.agent_runs import resume_run
from tests.integration.test_agent_analysis import runner
engine = create_engine(os.environ["RECOVERY_TEST_URL"], connect_args={
    "options": "-csearch_path=" + os.environ["RECOVERY_TEST_SCHEMA"], "connect_timeout": 3
})
case = SimpleNamespace(
    engine=engine,
    identity=Identity.model_validate_json(os.environ["RECOVERY_TEST_IDENTITY"]),
    ticket_id=UUID(os.environ["RECOVERY_TEST_TICKET"])
)
harness, factory, calls = runner(case)
result = asyncio.run(resume_run(harness, UUID(os.environ["RECOVERY_TEST_RUN"]), factory))
print(json.dumps({"status": result.status,
    "recommendation": result.result.recommendation if result.result else None,
    "calls": len(calls)}))
engine.dispose()
"""
    child = subprocess.run(
        [sys.executable, "-c", program],
        env=environment,
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    assert child.returncode == 0, child.stderr[-2000:]
    assert json.loads(child.stdout.strip().splitlines()[-1]) == {
        "status": "completed",
        "recommendation": "request_approval",
        "calls": 0,
    }


def test_pending_model_writes_survive_checkpoint_commit_interruption(
    committed_assessment_case, monkeypatch
):
    from app.agents.checkpoints import PostgresCheckpoints

    case = committed_assessment_case
    original = PostgresCheckpoints.put

    def interrupted(self, config, checkpoint, metadata, new_versions):
        if "decision" in checkpoint["channel_values"]:
            raise RuntimeError("interrupted checkpoint commit")
        return original(self, config, checkpoint, metadata, new_versions)

    monkeypatch.setattr(PostgresCheckpoints, "put", interrupted)
    harness, factory, calls = runner(case)
    request_id = uuid4()
    with pytest.raises(RuntimeError, match="interrupted checkpoint commit"):
        asyncio.run(execute_run(harness, case.ticket_id, request_id, factory))
    assert len(calls) == 4
    monkeypatch.setattr(PostgresCheckpoints, "put", original)
    fresh, factory2, calls2 = runner(case)
    resumed = asyncio.run(execute_run(fresh, case.ticket_id, request_id, factory2))
    assert resumed.status == "completed" and resumed.result.recommendation == "request_approval"
    assert not calls2


@pytest.mark.parametrize("phase", ["stale", "revoked", "expired", "busy", "config", "budget"])
def test_resume_revalidates_authority_state_and_budget(
    committed_assessment_case, monkeypatch, phase
):
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.agents.workflow import AnalysisWorkflow
    from app.auth.access import AccessDenied
    from app.db.models import AccessBinding, AgentRun, Order, Ticket
    from app.services.agent_handoff import HandoffConflict

    case = committed_assessment_case
    original = AnalysisWorkflow.eligibility

    async def stop(self, state):
        raise RuntimeError("paused")

    monkeypatch.setattr(AnalysisWorkflow, "eligibility", stop)
    harness, factory, _ = runner(case)
    request_id = uuid4()
    with pytest.raises(RuntimeError, match="paused"):
        asyncio.run(execute_run(harness, case.ticket_id, request_id, factory))
    monkeypatch.setattr(AnalysisWorkflow, "eligibility", original)
    with Session(case.engine) as db, db.begin():
        row = db.scalar(select(AgentRun))
        if phase == "stale":
            ticket = db.get(Ticket, case.ticket_id)
            db.get(Order, ticket.order_id).paid_amount_minor += 1
        elif phase == "revoked":
            db.scalar(
                select(AccessBinding).where(AccessBinding.subject == case.identity.subject)
            ).enabled = False
        elif phase == "expired":
            row.created_at = datetime.now(UTC) - timedelta(days=2)
            row.expires_at = datetime.now(UTC) - timedelta(days=1)
        elif phase == "busy":
            row.lease_token, row.lease_expires_at = (
                uuid4(),
                datetime.now(UTC) + timedelta(seconds=60),
            )
        elif phase == "config":
            row.config_hash = "0" * 64
        else:
            row.budget = {"steps": harness.config.max_steps}
    fresh, new_factory, new_calls = runner(case)
    if phase in ("revoked", "busy"):
        with pytest.raises(AccessDenied if phase == "revoked" else HandoffConflict):
            asyncio.run(execute_run(fresh, case.ticket_id, request_id, new_factory))
    else:
        result = asyncio.run(execute_run(fresh, case.ticket_id, request_id, new_factory))
        reason = result.reason_code if result.status == "blocked" else result.result.reason_code
        assert (
            reason
            == {
                "stale": "CASE_CHANGED_RETRY",
                "expired": "AGENT_RUN_EXPIRED",
                "config": "AGENT_CONFIGURATION_CHANGED",
                "budget": "STEP_BUDGET_EXCEEDED",
            }[phase]
        )
    assert not new_calls
