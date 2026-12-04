"""Optional bounded OTLP/HTTP JSON export; no SDK, auto-instrumentation or audit writes."""

import asyncio
import json
import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import time_ns
from typing import Literal
from uuid import uuid4

import httpx

from app.config import Settings
from app.observability.context import WorkflowTrace

logger = logging.getLogger(__name__)
KINDS = Literal["agent", "tool", "retriever", "guardrail", "generation", "span"]


@dataclass
class Observation:
    name: str
    kind: str
    parent: str | None
    id: str = field(default_factory=lambda: uuid4().hex[:16])
    start: int = field(default_factory=time_ns)
    end: int = 0
    error: bool = False
    attributes: dict = field(default_factory=dict)


_active: ContextVar[tuple[str, Observation] | None] = ContextVar("support_trace_span", default=None)


class AgentTrace:
    def __init__(self, settings: Settings, context: WorkflowTrace, *, transport=None):
        self.settings, self.context, self.transport = settings, context, transport
        self.observations: list[Observation] = []

    @contextmanager
    def span(self, name: str, kind: KINDS):
        parent = _active.get()
        observation = Observation(
            name, kind, parent[1].id if parent and parent[0] == self.context.trace_id else None
        )
        token = _active.set((self.context.trace_id, observation))
        try:
            yield
        except BaseException:
            observation.error = True
            raise
        finally:
            observation.end = max(observation.start + 1, time_ns())
            if len(self.observations) < 64:
                self.observations.append(observation)
            _active.reset(token)

    def generation(
        self,
        *,
        model: str,
        prompt_hash: str,
        input_tokens: int,
        output_tokens: int,
        cost_microusd: int,
    ):
        current = _active.get()
        if current and current[0] == self.context.trace_id:
            current[1].attributes.update(
                {
                    "langfuse.observation.model.name": model,
                    "langfuse.observation.metadata.prompt_sha256": prompt_hash,
                    "langfuse.observation.usage_details": json.dumps(
                        {"input": input_tokens, "output": output_tokens}
                    ),
                    "langfuse.observation.cost_details": json.dumps(
                        {"total": cost_microusd / 1000000}
                    ),
                }
            )

    def outcome(self, code: str, status: str) -> None:
        current = _active.get()
        if current and current[0] == self.context.trace_id and re.fullmatch(r"[A-Z_]{1,100}", code):
            current[1].attributes["langfuse.observation.metadata.reason_code"] = code
            current[1].attributes["langfuse.observation.metadata.status"] = status

    def retrieval(self, citation_ids: list[str]) -> None:
        current = _active.get()
        if current and current[0] == self.context.trace_id:
            ids = [value for value in citation_ids if re.fullmatch(r"pol_[0-9a-f]{64}", value)][:5]
            current[1].attributes["langfuse.observation.metadata.citation_ids"] = json.dumps(ids)

    def payload(self) -> dict:
        spans = []
        for observation in self.observations:
            attributes = {
                "langfuse.observation.type": observation.kind,
                "langfuse.trace.name": "support-resolution-agent",
                "langfuse.session.id": self.context.session_id,
                "langfuse.environment": self.settings.environment,
                **{f"langfuse.trace.metadata.{k}": v for k, v in self.context.metadata.items()},
                **observation.attributes,
            }
            spans.append(
                {
                    "traceId": self.context.trace_id,
                    "spanId": observation.id,
                    **({"parentSpanId": observation.parent} if observation.parent else {}),
                    "name": observation.name,
                    "kind": 1,
                    "startTimeUnixNano": str(observation.start),
                    "endTimeUnixNano": str(observation.end),
                    "attributes": [
                        {"key": k, "value": {"stringValue": str(v)}} for k, v in attributes.items()
                    ],
                    "status": {"code": 2 if observation.error else 1},
                }
            )
        return {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [
                            {"key": "service.name", "value": {"stringValue": "support-resolution"}}
                        ]
                    },
                    "scopeSpans": [
                        {"scope": {"name": "support.agent", "version": "1"}, "spans": spans}
                    ],
                }
            ]
        }

    async def export(self) -> bool:
        if not self.settings.langfuse_enabled or not self.observations:
            return False
        try:
            async with (
                asyncio.timeout(2),
                httpx.AsyncClient(
                    timeout=1,
                    transport=self.transport,
                    trust_env=False,
                    follow_redirects=False,
                    auth=(
                        self.settings.langfuse_public_key,
                        self.settings.langfuse_secret_key.get_secret_value(),
                    ),
                ) as client,
            ):
                async with client.stream(
                    "POST",
                    self.settings.langfuse_base_url.rstrip("/") + "/api/public/otel/v1/traces",
                    json=self.payload(),
                    headers={"x-langfuse-ingestion-version": "4"},
                ) as response:
                    if response.status_code != 200:
                        raise ValueError("Trace export rejected")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > 8192:
                            raise ValueError("Oversized trace acknowledgement")
                        body.extend(chunk)
                    result = json.loads(body or b"{}")
                    if result.get("partialSuccess", {}).get("rejectedSpans", 0) not in (0, "0"):
                        raise ValueError("Partial trace rejection")
            return True
        except Exception:
            logger.warning("agent_trace_export_failed trace_id=%s", self.context.trace_id)
            return False
