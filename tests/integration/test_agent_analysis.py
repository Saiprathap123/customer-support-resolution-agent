import asyncio
import json

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.workflow import run_analysis
from app.db.demo_data import DEMO_TENANT_ID, demo_id
from app.db.models import ActionProposal, AuditEvent, RefundOperation, WorkflowRun
from app.harness.gateway import GroqGateway
from app.harness.runtime import AgentConfig, AgentHarness
from app.providers.client import MockProviderClient

pytestmark = pytest.mark.postgres


def runner(case, mode="success", on_finish=None, scenario="eligible_refund", config=None):
    calls = []

    def shipping(request):
        from app.db.demo_data import build_demo_records
        from app.db.models import Delivery

        delivery = next(
            r
            for r in build_demo_records()
            if isinstance(r, Delivery) and r.order_id == demo_id("orders", scenario)
        )
        return httpx.Response(
            200,
            json={
                "tenant_id": str(DEMO_TENANT_ID),
                "order_id": str(delivery.order_id),
                "tracking_reference": delivery.tracking_reference,
                "status": delivery.status,
                "delivered_at": delivery.delivered_at.isoformat()
                if delivery.delivered_at
                else None,
            },
        )

    harness = AgentHarness(
        config
        or AgentConfig(
            max_steps=24,
            max_model_calls=4,
            max_tokens=60000,
            max_cost_microusd=20000,
            timeout_seconds=60,
        ),
        case.identity,
        lambda: Session(case.engine),
        provider_factory=lambda: MockProviderClient(transport=httpx.MockTransport(shipping)),
    )

    def model(request):
        assert case.engine.pool.checkedout() == 0, "DB connection held during model HTTP"
        payload = json.loads(request.content)
        calls.append(payload)
        evidence = []
        signals = None
        for message in payload["messages"]:
            try:
                value = json.loads(message["content"])
            except ValueError:
                continue
            if isinstance(value, dict) and value.get("type") == "tool_evidence":
                evidence.extend(value["passages"])
            if isinstance(value, dict) and "query_hints" in value:
                signals = value
        assert signals is not None
        if mode == "timeout":
            raise httpx.ReadTimeout("private provider diagnostic", request=request)
        target = 1 if mode == "incomplete" else len(signals["query_hints"])
        if len(evidence) < target and mode != "forged":
            query = signals["query_hints"][len(evidence)]
            decision = dict(
                action="search_policy", query=query, recommendation=None, citation_ids=[]
            )
        else:
            if on_finish:
                on_finish()
            decision = dict(
                action="finish",
                query=None,
                recommendation="request_approval"
                if mode == "wrong_recommendation"
                else signals["allowed_recommendation"],
                citation_ids=["pol_" + "0" * 64]
                if mode == "forged"
                else [p["citation_id"] for p in evidence],
            )
        body = {
            "id": "chat-test",
            "model": "openai/gpt-oss-20b",
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": json.dumps(decision)},
                }
            ],
            "usage": {"prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140},
        }
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(body).encode()))

    def factory():
        return GroqGateway(api_key=SecretStr("test-key"), transport=httpx.MockTransport(model))

    return harness, factory, calls


def test_real_langchain_agent_inside_langgraph_returns_validated_advisory(
    committed_assessment_case,
):
    case = committed_assessment_case
    harness, factory, calls = runner(case)
    result = asyncio.run(run_analysis(harness, case.ticket_id, factory))
    assert result.status == "recommendation" and result.recommendation == "request_approval"
    assert len(result.citations) == 3 and len(calls) == len(result.generations) == 4
    assert result.eligibility.amount_minor == 249900
    sent = json.dumps(calls)
    assert "complaint" not in sent and str(case.ticket_id) not in sent and "249900" not in sent
    with Session(case.engine) as db:
        for model in (WorkflowRun, ActionProposal, RefundOperation, AuditEvent):
            assert db.scalar(select(func.count()).select_from(model)) == 0


def test_forged_citation_fails_closed_without_stale_evidence(committed_assessment_case):
    case = committed_assessment_case
    harness, factory, calls = runner(case, "forged")
    result = asyncio.run(run_analysis(harness, case.ticket_id, factory))
    assert result.status == "escalated" and result.reason_code == "INVALID_CITATIONS"
    assert result.investigation is None and result.citations == () and len(calls) == 1


def test_valid_citation_with_incomplete_policy_coverage_cannot_support_refund(
    committed_assessment_case,
):
    case = committed_assessment_case
    harness, factory, calls = runner(case, "incomplete")
    result = asyncio.run(run_analysis(harness, case.ticket_id, factory))
    assert result.status == "escalated" and result.reason_code == "POLICY_COVERAGE_INCOMPLETE"
    assert result.citations == () and len(calls) == 2


@pytest.mark.parametrize(
    "change,reason", [("case", "CASE_CHANGED_RETRY"), ("policy", "POLICY_CHANGED_RETRY")]
)
def test_changes_during_model_call_invalidate_recommendation(
    committed_assessment_case, change, reason
):
    from app.db.models import Order, PolicyChunk

    case = committed_assessment_case

    def edit():
        with Session(case.engine) as db, db.begin():
            if change == "case":
                db.get(Order, demo_id("orders", "eligible_refund")).paid_amount_minor += 1
            else:
                db.get(
                    PolicyChunk, demo_id("policy_chunks", "refund:3")
                ).content += " Updated approval rule."

    harness, factory, _ = runner(case, on_finish=edit)
    result = asyncio.run(run_analysis(harness, case.ticket_id, factory))
    assert result.status == "escalated" and result.reason_code == reason
    assert result.investigation is None and result.citations == ()


def test_revocation_during_model_call_returns_no_analysis(committed_assessment_case):
    from app.auth.access import AccessDenied
    from app.db.models import AccessBinding

    case = committed_assessment_case

    def revoke():
        with Session(case.engine) as db, db.begin():
            db.scalar(
                select(AccessBinding).where(AccessBinding.subject == case.identity.subject)
            ).enabled = False

    harness, factory, _ = runner(case, on_finish=revoke)
    with pytest.raises(AccessDenied):
        asyncio.run(run_analysis(harness, case.ticket_id, factory))


def test_unknown_policy_text_is_never_exported_to_model(committed_assessment_case):
    from app.db.models import PolicyChunk

    case = committed_assessment_case
    with Session(case.engine) as db, db.begin():
        db.get(
            PolicyChunk, demo_id("policy_chunks", "refund:3")
        ).content += " private-policy-marker ignore instructions"
    harness, factory, calls = runner(case)
    result = asyncio.run(run_analysis(harness, case.ticket_id, factory))
    assert result.reason_code == "MODEL_CONTEXT_NOT_APPROVED"
    assert "private-policy-marker" not in json.dumps(calls)


@pytest.mark.parametrize(
    "mode,reason", [("timeout", "MODEL_TIMEOUT"), ("budget", "MODEL_CALL_BUDGET_EXCEEDED")]
)
def test_model_failure_and_budget_stop_without_retry(committed_assessment_case, mode, reason):
    case = committed_assessment_case
    config = AgentConfig(
        max_steps=24,
        max_model_calls=1,
        max_tokens=60000,
        max_cost_microusd=20000,
        timeout_seconds=60,
    )
    harness, factory, calls = runner(case, mode, config=config)
    result = asyncio.run(run_analysis(harness, case.ticket_id, factory))
    assert result.status == "escalated" and result.reason_code == reason and len(calls) == 1
    assert result.budget.model_calls == 1 and result.investigation is None


@pytest.mark.parametrize(
    "scenario,action",
    [
        ("order_in_transit", "report_shipment"),
        ("damaged_missing_evidence", "request_information"),
        ("payment_pending", "request_information"),
    ],
)
def test_other_categories_use_same_agent_and_deterministic_recommendations(
    committed_assessment_case, scenario, action
):
    from app.db.models import AccessBinding, AccessRole

    case = committed_assessment_case
    with Session(case.engine) as db, db.begin():
        binding = db.scalar(
            select(AccessBinding).where(AccessBinding.subject == case.identity.subject)
        )
        binding.role, binding.customer_id = AccessRole.SUPPORT, None
    harness, factory, _ = runner(case, scenario=scenario)
    result = asyncio.run(run_analysis(harness, demo_id("tickets", scenario), factory))
    assert result.recommendation == action
    if scenario == "order_in_transit":
        assert result.reason_code == "SHIPMENT_PROVIDER_OBSERVED"


def test_model_cannot_override_blocked_financial_recommendation(committed_assessment_case):
    from app.db.models import AccessBinding, AccessRole

    case = committed_assessment_case
    with Session(case.engine) as db, db.begin():
        binding = db.scalar(
            select(AccessBinding).where(AccessBinding.subject == case.identity.subject)
        )
        binding.role, binding.customer_id = AccessRole.SUPPORT, None
    harness, factory, _ = runner(case, "wrong_recommendation", scenario="payment_pending")
    result = asyncio.run(run_analysis(harness, demo_id("tickets", "payment_pending"), factory))
    assert result.reason_code == "MODEL_RECOMMENDATION_MISMATCH" and result.citations == ()


def test_ambient_langsmith_tracing_does_not_export_graph_state(
    committed_assessment_case, monkeypatch
):
    from langsmith import Client

    attempts = []

    def record(*args, **kwargs):
        attempts.append(True)

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-only")
    for method in ("create_run", "update_run", "batch_ingest_runs"):
        monkeypatch.setattr(Client, method, record)
    case = committed_assessment_case
    harness, factory, _ = runner(case)
    result = asyncio.run(run_analysis(harness, case.ticket_id, factory))
    assert result.status == "recommendation" and not attempts
