import asyncio
import json
from uuid import uuid4

import httpx

from app.config import Settings
from app.observability.context import workflow_trace
from app.observability.langfuse import AgentTrace


def test_export_is_redacted_otlp_with_linked_observations():
    sent = []

    def receive(request):
        sent.append(request)
        return httpx.Response(200, json={})

    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://u:p@localhost/test",
        langfuse_enabled=True,
        langfuse_public_key="pk-test",
        langfuse_secret_key="sk-test",
    )
    trace = AgentTrace(
        settings, workflow_trace(uuid4(), uuid4(), uuid4()), transport=httpx.MockTransport(receive)
    )
    with trace.span("agent", "agent"):
        with trace.span("generation", "generation"):
            trace.generation(
                model="openai/gpt-oss-20b",
                prompt_hash="a" * 64,
                input_tokens=100,
                output_tokens=40,
                cost_microusd=32,
            )
    assert asyncio.run(trace.export())
    assert len(sent) == 1 and sent[0].url.path == "/api/public/otel/v1/traces"
    assert sent[0].headers["x-langfuse-ingestion-version"] == "4"
    spans = json.loads(sent[0].content)["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert len(spans) == 2 and spans[0]["parentSpanId"] == spans[1]["spanId"]
    content = sent[0].content.decode()
    assert "sk-test" not in content and "complaint" not in content and "prompt_hash" not in content


def test_disabled_and_failed_export_do_not_break_business_work():
    def forbidden(request):
        raise httpx.ReadTimeout("secret error diagnostics")

    settings = Settings(_env_file=None, database_url="postgresql+psycopg://u:p@localhost/test")
    trace = AgentTrace(
        settings,
        workflow_trace(uuid4(), uuid4(), uuid4()),
        transport=httpx.MockTransport(forbidden),
    )
    with trace.span("validate", "guardrail"):
        pass
    assert not asyncio.run(trace.export())
    enabled = settings.model_copy(update={"langfuse_enabled": True})
    trace = AgentTrace(enabled, trace.context, transport=httpx.MockTransport(forbidden))
    with trace.span("validate", "guardrail"):
        pass
    assert not asyncio.run(trace.export())
