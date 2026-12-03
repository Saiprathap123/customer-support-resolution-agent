"""One bounded structured-generation transport. No database, tools or financial actions."""

import asyncio
import json
import math
import re
from hashlib import sha256
from types import TracebackType
from typing import Self, TypeVar

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from app.harness.runtime import RunBudget
from app.schemas.model_io import GenerationRequest, GenerationResult, ModelUsage

ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
SUPPORTED_MODEL = "openai/gpt-oss-20b"
MAX_REQUEST_BYTES = 32768
MAX_RESPONSE_BYTES = 131072
FRAMING_MARGIN_TOKENS = 1024
Output = TypeVar("Output", bound=BaseModel)


class ModelGatewayError(Exception):
    def __init__(
        self,
        code: str,
        *,
        retryable: bool = False,
        http_status: int | None = None,
        retry_after_seconds: int | None = None,
    ) -> None:
        self.code, self.retryable = code, retryable
        self.http_status, self.retry_after_seconds = http_status, retry_after_seconds
        super().__init__(code)


class _Message(BaseModel):
    model_config = ConfigDict(extra="ignore")
    role: str
    content: str | None = Field(repr=False)
    refusal: str | None = Field(default=None, repr=False)
    tool_calls: list[dict] | None = Field(default=None, repr=False)
    function_call: dict | None = Field(default=None, repr=False)


class _Choice(BaseModel):
    model_config = ConfigDict(extra="ignore")
    message: _Message
    finish_reason: str | None


class _Envelope(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(pattern=r"^[A-Za-z0-9_.:\-]{1,200}$")
    model: str = Field(max_length=100)
    choices: list[_Choice] = Field(min_length=1, max_length=1)
    usage: ModelUsage


def _json(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _closed_schema(output_type: type[BaseModel]) -> dict:
    schema = output_type.model_json_schema()
    if schema.get("type") != "object" or output_type.model_config.get("extra") != "forbid":
        raise ModelGatewayError("MODEL_SCHEMA_UNSUPPORTED")

    def check(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                if node.get("additionalProperties") is not False or set(
                    node.get("required", [])
                ) != set(node.get("properties", {})):
                    raise ModelGatewayError("MODEL_SCHEMA_UNSUPPORTED")
            for child in node.values():
                check(child)
        elif isinstance(node, list):
            for child in node:
                check(child)

    check(schema)
    return schema


def _no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _load_json(value: str | bytes):
    def invalid_constant(value):
        raise ValueError("Nonstandard JSON constant")

    return json.loads(value, object_pairs_hook=_no_duplicates, parse_constant=invalid_constant)


class GroqGateway:
    def __init__(
        self,
        *,
        api_key: SecretStr,
        model: str = SUPPORTED_MODEL,
        timeout_seconds: float = 10,
        input_cost_microusd_per_million: int = 170000,
        output_cost_microusd_per_million: int = 360000,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        key = api_key.get_secret_value()
        if not key.strip():
            raise ModelGatewayError("MODEL_NOT_CONFIGURED")
        if len(key) > 512 or any(not 33 <= ord(character) <= 126 for character in key):
            raise ModelGatewayError("MODEL_CONFIGURATION_INVALID")
        if model != SUPPORTED_MODEL:
            raise ModelGatewayError("MODEL_UNSUPPORTED")
        rates = (input_cost_microusd_per_million, output_cost_microusd_per_million)
        if (
            not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 30
            or any(type(rate) is not int or not 0 <= rate <= 1000000000 for rate in rates)
        ):
            raise ModelGatewayError("MODEL_CONFIGURATION_INVALID")
        self.model, self.timeout_seconds, self.rates = model, timeout_seconds, rates
        self.http = httpx.AsyncClient(
            headers={
                "Authorization": f"Bearer {api_key.get_secret_value()}",
                "Accept": "application/json",
                "Accept-Encoding": "identity",
            },
            timeout=timeout_seconds,
            trust_env=False,
            follow_redirects=False,
            transport=transport or httpx.AsyncHTTPTransport(retries=0),
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.http.aclose()

    def _cost(self, input_tokens: int, output_tokens: int) -> int:
        return (input_tokens * self.rates[0] + 999999) // 1000000 + (
            output_tokens * self.rates[1] + 999999
        ) // 1000000

    @staticmethod
    def _http_error(response: httpx.Response) -> ModelGatewayError:
        status = response.status_code
        code = {
            401: "MODEL_AUTHENTICATION_FAILED",
            403: "MODEL_AUTHENTICATION_FAILED",
            429: "MODEL_RATE_LIMITED",
            408: "MODEL_TIMEOUT",
            504: "MODEL_TIMEOUT",
        }.get(status)
        if code is None:
            code = (
                "MODEL_REDIRECT_REJECTED"
                if 300 <= status < 400
                else "MODEL_UNAVAILABLE"
                if status >= 500
                else "MODEL_REQUEST_REJECTED"
                if 400 <= status < 500
                else "MODEL_HTTP_ERROR"
            )
        retry_after = response.headers.get("retry-after", "")
        seconds = int(retry_after) if re.fullmatch(r"[0-9]{1,4}", retry_after) else None
        if seconds is not None and seconds > 3600:
            seconds = None
        return ModelGatewayError(
            code,
            retryable=status in (408, 429) or status >= 500,
            http_status=status,
            retry_after_seconds=seconds,
        )

    async def generate(
        self, request: GenerationRequest, output_type: type[Output], budget: RunBudget
    ) -> GenerationResult[Output]:
        try:
            schema = _closed_schema(output_type)
            name = output_type.__name__
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
                raise ModelGatewayError("MODEL_SCHEMA_UNSUPPORTED")
            payload = {
                "model": self.model,
                "messages": [message.model_dump() for message in request.messages],
                "max_completion_tokens": request.max_output_tokens,
                "stream": False,
                "reasoning_effort": "low",
                "reasoning_format": "hidden",
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": name,
                        "strict": True,
                        "schema": schema,
                    },
                },
            }
            body = _json(payload)
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise ModelGatewayError("MODEL_REQUEST_INVALID") from None
        if len(body) > MAX_REQUEST_BYTES:
            raise ModelGatewayError("MODEL_REQUEST_TOO_LARGE")
        # Byte-envelope estimate includes the schema; it is not a tokenizer or billing guarantee.
        input_ceiling = len(body) + FRAMING_MARGIN_TOKENS
        token_reservation = input_ceiling + request.max_output_tokens
        budget.reserve_model_call(
            max_tokens=token_reservation,
            max_cost_microusd=self._cost(input_ceiling, request.max_output_tokens),
        )
        chunks = []
        try:
            async with asyncio.timeout(min(self.timeout_seconds, budget.remaining_seconds())):
                async with self.http.stream(
                    "POST", ENDPOINT, content=body, headers={"Content-Type": "application/json"}
                ) as response:
                    if response.status_code != 200:
                        raise self._http_error(response)
                    if response.headers.get("content-encoding", "identity") != "identity":
                        raise ModelGatewayError("MODEL_INVALID_RESPONSE")
                    size = 0
                    async for chunk in response.aiter_raw(chunk_size=8192):
                        size += len(chunk)
                        if size > MAX_RESPONSE_BYTES:
                            raise ModelGatewayError("MODEL_RESPONSE_TOO_LARGE")
                        chunks.append(chunk)
        except (TimeoutError, httpx.TimeoutException):
            budget.halt("MODEL_USAGE_UNCONFIRMED")
            raise ModelGatewayError("MODEL_TIMEOUT", retryable=True) from None
        except asyncio.CancelledError:
            budget.halt("MODEL_USAGE_UNCONFIRMED")
            raise
        except httpx.TransportError:
            budget.halt("MODEL_USAGE_UNCONFIRMED")
            raise ModelGatewayError("MODEL_UNAVAILABLE", retryable=True) from None
        except ModelGatewayError as exc:
            if exc.http_status is None or exc.http_status >= 500:
                budget.halt("MODEL_USAGE_UNCONFIRMED")
            raise
        budget.check_time()
        try:
            envelope = _Envelope.model_validate(_load_json(b"".join(chunks)), strict=True)
        except (ValidationError, ValueError, TypeError, RecursionError):
            budget.halt("MODEL_USAGE_UNCONFIRMED")
            raise ModelGatewayError("MODEL_INVALID_RESPONSE") from None
        if (
            envelope.usage.total_tokens > token_reservation
            or envelope.usage.completion_tokens > request.max_output_tokens
        ):
            budget.halt("MODEL_USAGE_EXCEEDED")
            raise ModelGatewayError("MODEL_USAGE_EXCEEDED")
        if envelope.model != self.model:
            budget.halt("MODEL_MISMATCH")
            raise ModelGatewayError("MODEL_MISMATCH")
        choice = envelope.choices[0]
        if choice.message.refusal or choice.finish_reason == "content_filter":
            raise ModelGatewayError("MODEL_REFUSED")
        if (
            choice.message.tool_calls
            or choice.message.function_call
            or choice.finish_reason == "tool_calls"
        ):
            raise ModelGatewayError("MODEL_UNEXPECTED_TOOL_CALL")
        if choice.finish_reason == "length":
            raise ModelGatewayError("MODEL_OUTPUT_TRUNCATED")
        if (
            choice.finish_reason != "stop"
            or choice.message.role != "assistant"
            or choice.message.content is None
        ):
            raise ModelGatewayError("MODEL_INVALID_RESPONSE")
        try:
            _load_json(choice.message.content)
            output = output_type.model_validate_json(choice.message.content, strict=True)
        except (ValidationError, ValueError, TypeError, RecursionError):
            raise ModelGatewayError("MODEL_OUTPUT_INVALID") from None
        budget.check_time()
        return GenerationResult(
            output=output,
            usage=envelope.usage,
            model=self.model,
            prompt_version=request.prompt_version,
            prompt_sha256=sha256(body).hexdigest(),
            response_id=envelope.id,
            estimated_cost_microusd=self._cost(
                envelope.usage.prompt_tokens, envelope.usage.completion_tokens
            ),
        )
