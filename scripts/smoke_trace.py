"""Explicit synthetic Langfuse connectivity check; preview makes no network calls."""

import argparse
import asyncio
import json
from uuid import uuid4

from app.config import get_settings
from app.observability.context import workflow_trace
from app.observability.langfuse import AgentTrace


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)
    if not args.live:
        print(
            json.dumps(
                {
                    "mode": "preview",
                    "network_calls": 0,
                    "instructions": "Configure Langfuse, enable export, then pass --live",
                }
            )
        )
        return 0
    settings = get_settings()
    if not settings.langfuse_enabled:
        print(json.dumps({"accepted": False, "reason": "LANGFUSE_DISABLED"}))
        return 1
    context = workflow_trace(uuid4(), uuid4(), uuid4())
    trace = AgentTrace(settings, context)
    with trace.span("synthetic.connectivity-check", "span"):
        trace.outcome("SYNTHETIC_TRACE_CHECK", "test")
    accepted = asyncio.run(trace.export())
    print(
        json.dumps(
            {
                "accepted": accepted,
                "trace_id": context.trace_id,
                "note": "HTTP acceptance does not prove dashboard visibility",
            }
        )
    )
    return 0 if accepted else 1


if __name__ == "__main__":
    raise SystemExit(main())
