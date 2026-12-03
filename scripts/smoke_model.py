"""Preview offline; --live sends one fictional classification request, with no database access."""

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from app.config import Settings
from app.harness.gateway import SUPPORTED_MODEL, GroqGateway, ModelGatewayError
from app.harness.runtime import AgentConfig, BudgetExceeded, RunBudget
from app.schemas.model_io import GenerationRequest, ModelMessage

PROMPT_VERSION = "gateway-smoke-v1"


class SmokeClassification(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    category: Literal["refund", "order_status", "damaged_item"]


def smoke_request() -> GenerationRequest:
    return GenerationRequest(
        prompt_version=PROMPT_VERSION,
        max_output_tokens=512,
        messages=(
            ModelMessage(
                role="system",
                content=(
                    "Classify the fictional support request using the required JSON schema. "
                    "Do not decide eligibility, approve or execute any action."
                ),
            ),
            ModelMessage(
                role="user", content="I returned my headphones last week and would like a refund."
            ),
        ),
    )


async def _live(settings: Settings) -> dict:
    budget = RunBudget(
        AgentConfig(max_model_calls=1, max_tokens=10000, max_cost_microusd=1000, timeout_seconds=15)
    )
    async with GroqGateway(
        api_key=settings.groq_api_key,
        model=settings.groq_model,
        timeout_seconds=settings.groq_timeout_seconds,
        input_cost_microusd_per_million=settings.groq_input_cost_microusd_per_million,
        output_cost_microusd_per_million=settings.groq_output_cost_microusd_per_million,
    ) as gateway:
        result = await gateway.generate(smoke_request(), SmokeClassification, budget)
    return {
        "mode": "live",
        "success": result.output.category == "refund",
        "model": result.model,
        "category": result.output.category,
        "prompt_version": result.prompt_version,
        "prompt_sha256": result.prompt_sha256,
        "usage": result.usage.model_dump(),
        "estimated_cost_microusd": result.estimated_cost_microusd,
        "cost_basis": "configured_tariff_estimate_not_invoice",
        "model_calls": budget.model_calls,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Send exactly one synthetic request")
    args = parser.parse_args(argv)
    if not args.live:
        print(
            json.dumps(
                {
                    "mode": "preview",
                    "provider": "groq",
                    "model": SUPPORTED_MODEL,
                    "prompt_version": PROMPT_VERSION,
                    "network_calls": 0,
                    "fixture": "fictional-refund-classification-v1",
                }
            )
        )
        return 0
    try:
        configured = Settings()
        result = asyncio.run(_live(configured))
    except (ValidationError, OSError, UnicodeError):
        print("Invalid model configuration; check .env and GROQ settings.", file=sys.stderr)
        return 2
    except ModelGatewayError as exc:
        print(
            json.dumps(
                {
                    "success": False,
                    "error_code": exc.code,
                    "http_status": exc.http_status,
                    "retryable": exc.retryable,
                    "retry_after_seconds": exc.retry_after_seconds,
                }
            ),
            file=sys.stderr,
        )
        return 1
    except BudgetExceeded:
        print("Model smoke stopped: run budget exhausted.", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
