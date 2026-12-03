import asyncio
import json

import httpx
import pytest
from pydantic import BaseModel, ConfigDict, SecretStr

from app.harness.gateway import GroqGateway, ModelGatewayError
from app.harness.runtime import AgentConfig, BudgetExceeded, RunBudget
from app.schemas.model_io import GenerationRequest, ModelMessage


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    category: str


def command():
    return GenerationRequest(
        prompt_version="gateway-test-v1",
        messages=(
            ModelMessage(role="system", content="Classify fictional support requests."),
            ModelMessage(role="user", content="Synthetic returned headphones; refund requested."),
        ),
        max_output_tokens=128,
    )


def response():
    return {
        "id": "chatcmpl-test",
        "model": "openai/gpt-oss-20b",
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": '{"category":"refund"}'},
            }
        ],
        "usage": {"prompt_tokens": 25, "completion_tokens": 10, "total_tokens": 35},
    }


def wire_response(payload):
    return httpx.Response(
        200,
        stream=httpx.ByteStream(json.dumps(payload).encode()),
        headers={"Content-Type": "application/json"},
    )


def run(handler, *, payload=None, budget=None, output_type=Answer):
    async def generate():
        async with GroqGateway(
            api_key=SecretStr("test-provider-key"), transport=httpx.MockTransport(handler)
        ) as gateway:
            return await gateway.generate(
                payload or command(), output_type, budget or RunBudget(AgentConfig())
            )

    return asyncio.run(generate())


def test_gateway_reserves_before_sending_and_returns_validated_data():
    budget = RunBudget(AgentConfig())
    calls = []

    def handle(request):
        calls.append(request)
        assert request.url == "https://api.groq.com/openai/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer test-provider-key"
        assert budget.model_calls == 1 and budget.reserved_tokens > 128
        body = json.loads(request.content)
        assert body["response_format"]["json_schema"]["strict"] is True
        assert body["max_completion_tokens"] == 128 and body["reasoning_format"] == "hidden"
        assert "tools" not in body and "user" not in body
        return wire_response(response())

    result = run(handle, budget=budget)
    assert result.output.category == "refund" and result.usage.total_tokens == 35
    assert len(result.prompt_sha256) == 64 and len(calls) == 1


@pytest.mark.parametrize(
    "status,code",
    [
        (401, "MODEL_AUTHENTICATION_FAILED"),
        (429, "MODEL_RATE_LIMITED"),
        (503, "MODEL_UNAVAILABLE"),
        (400, "MODEL_REQUEST_REJECTED"),
        (302, "MODEL_REDIRECT_REJECTED"),
    ],
)
def test_http_failures_are_redacted_and_never_automatically_retried(status, code):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(
            status,
            text="provider body includes secret-provider-text",
            headers={"Retry-After": "7", "Location": "https://other.example/"},
        )

    with pytest.raises(ModelGatewayError) as error:
        run(handle)
    assert error.value.code == code and error.value.http_status == status
    assert "secret-provider-text" not in str(error.value) and len(calls) == 1
    if status == 429:
        assert error.value.retryable and error.value.retry_after_seconds == 7


def test_budget_refusal_prevents_network_access():
    with pytest.raises(BudgetExceeded):
        run(
            lambda request: pytest.fail("Budget must block transport"),
            budget=RunBudget(AgentConfig(max_tokens=1)),
        )


@pytest.mark.parametrize(
    "case,code",
    [
        ("model", "MODEL_MISMATCH"),
        ("missing_usage", "MODEL_INVALID_RESPONSE"),
        ("negative_usage", "MODEL_INVALID_RESPONSE"),
        ("boolean_usage", "MODEL_INVALID_RESPONSE"),
        ("inconsistent_usage", "MODEL_INVALID_RESPONSE"),
        ("excess_usage", "MODEL_USAGE_EXCEEDED"),
        ("excess_output", "MODEL_USAGE_EXCEEDED"),
        ("refusal", "MODEL_REFUSED"),
        ("tool_call", "MODEL_UNEXPECTED_TOOL_CALL"),
        ("truncated", "MODEL_OUTPUT_TRUNCATED"),
        ("bad_json", "MODEL_OUTPUT_INVALID"),
        ("extra_field", "MODEL_OUTPUT_INVALID"),
        ("wrong_type", "MODEL_OUTPUT_INVALID"),
        ("duplicate_key", "MODEL_OUTPUT_INVALID"),
    ],
)
def test_invalid_provider_results_never_become_usable_model_output(case, code):
    data = response()
    choice = data["choices"][0]
    if case == "model":
        data["model"] = "different-model"
    elif case == "missing_usage":
        del data["usage"]
    elif case in (
        "negative_usage",
        "boolean_usage",
        "inconsistent_usage",
        "excess_usage",
        "excess_output",
    ):
        data["usage"] = {
            "negative_usage": {"prompt_tokens": -1, "completion_tokens": 0, "total_tokens": -1},
            "boolean_usage": {"prompt_tokens": True, "completion_tokens": 0, "total_tokens": 1},
            "inconsistent_usage": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 10},
            "excess_usage": {"prompt_tokens": 50000, "completion_tokens": 1, "total_tokens": 50001},
            "excess_output": {"prompt_tokens": 10, "completion_tokens": 129, "total_tokens": 139},
        }[case]
    elif case == "refusal":
        choice["message"]["refusal"] = "synthetic refusal"
    elif case == "tool_call":
        choice["message"]["tool_calls"] = [{"name": "execute_refund"}]
    elif case == "truncated":
        choice["finish_reason"] = "length"
    else:
        choice["message"]["content"] = {
            "bad_json": "private malformed model text",
            "extra_field": '{"category":"refund","approved":true}',
            "wrong_type": '{"category":123}',
            "duplicate_key": '{"category":"refund","category":"order_status"}',
        }[case]
    budget = RunBudget(AgentConfig())
    with pytest.raises(ModelGatewayError) as error:
        run(lambda request: wire_response(data), budget=budget)
    assert error.value.code == code
    assert "private malformed" not in str(error.value)
    assert budget.model_calls == 1 and budget.reserved_tokens > 0


def test_unknown_usage_halts_the_entire_run():
    data = response()
    del data["usage"]
    budget = RunBudget(AgentConfig())
    with pytest.raises(ModelGatewayError):
        run(lambda request: wire_response(data), budget=budget)
    with pytest.raises(BudgetExceeded, match="MODEL_USAGE_UNCONFIRMED"):
        budget.step()


@pytest.mark.parametrize("body", [b"not-json", b'{"usage":{},"usage":{}}', b'{"value":NaN}'])
def test_malformed_response_json_is_a_redacted_failure(body):
    with pytest.raises(ModelGatewayError, match="MODEL_INVALID_RESPONSE"):
        run(lambda request: httpx.Response(200, stream=httpx.ByteStream(body)))


def test_open_or_optional_output_schemas_fail_before_transport():
    class OpenSchema(BaseModel):
        value: str

    class OptionalSchema(BaseModel):
        model_config = ConfigDict(extra="forbid")
        value: str | None = None

    for output_type in (OpenSchema, OptionalSchema):
        with pytest.raises(ModelGatewayError, match="MODEL_SCHEMA_UNSUPPORTED"):
            run(
                lambda request: pytest.fail("Schema must be checked first"), output_type=output_type
            )


@pytest.mark.parametrize("kind", ["timeout", "transport"])
def test_transport_failure_retains_reservations_and_halts_unknown_usage(kind):
    budget = RunBudget(AgentConfig())
    calls = []

    def handle(request):
        calls.append(request)
        if kind == "timeout":
            raise httpx.ReadTimeout("private transport detail")
        raise httpx.ConnectError("private transport detail")

    with pytest.raises(ModelGatewayError) as error:
        run(handle, budget=budget)
    assert error.value.code == ("MODEL_TIMEOUT" if kind == "timeout" else "MODEL_UNAVAILABLE")
    assert "private transport" not in str(error.value) and len(calls) == 1
    with pytest.raises(BudgetExceeded):
        budget.step()


@pytest.mark.parametrize("limit", ["call", "run"])
def test_async_deadline_cancels_a_slow_call_without_retry(limit):
    calls = []

    async def handle(request):
        calls.append(request)
        await asyncio.sleep(0.1)
        return wire_response(response())

    async def invoke():
        async with GroqGateway(
            api_key=SecretStr("test-provider-key"),
            timeout_seconds=0.01 if limit == "call" else 10,
            transport=httpx.MockTransport(handle),
        ) as gateway:
            await gateway.generate(
                command(),
                Answer,
                RunBudget(
                    AgentConfig(
                        timeout_seconds=0.01 if limit == "run" else 30,
                    )
                ),
            )

    with pytest.raises(ModelGatewayError, match="MODEL_TIMEOUT"):
        asyncio.run(invoke())
    assert len(calls) == 1


def test_oversized_stream_is_closed_and_halts_unknown_usage():
    from app.harness.gateway import MAX_RESPONSE_BYTES

    closed = []

    class TooBig(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"x" * (MAX_RESPONSE_BYTES + 1)

        async def aclose(self):
            closed.append(True)

    budget = RunBudget(AgentConfig())
    with pytest.raises(ModelGatewayError, match="MODEL_RESPONSE_TOO_LARGE"):
        run(lambda request: httpx.Response(200, stream=TooBig()), budget=budget)
    assert closed
    with pytest.raises(BudgetExceeded, match="MODEL_USAGE_UNCONFIRMED"):
        budget.step()


def test_oversized_prompt_is_rejected_before_reserving_or_sending():
    large = GenerationRequest(
        prompt_version="large-v1",
        messages=tuple(ModelMessage(role="user", content="x" * 8000) for _ in range(5)),
    )
    budget = RunBudget(AgentConfig())
    with pytest.raises(ModelGatewayError, match="MODEL_REQUEST_TOO_LARGE"):
        run(lambda request: pytest.fail("Oversized prompt sent"), payload=large, budget=budget)
    assert budget.model_calls == 0


@pytest.mark.parametrize("key", ["", "key with spaces", "key\r\nheader", "nonascii-\u00e9"])
def test_missing_or_unsafe_key_is_a_redacted_configuration_error(key):
    with pytest.raises(ModelGatewayError):
        GroqGateway(api_key=SecretStr(key))


def test_prompt_and_model_text_are_not_exposed_by_repr_or_logs(caplog):
    caplog.set_level("DEBUG")
    request = GenerationRequest(
        prompt_version="private-v1",
        messages=(ModelMessage(role="user", content="private-prompt-text"),),
    )
    assert "private-prompt-text" not in repr(request)
    assert "private-prompt-text" not in repr(request.messages[0])
    data = response()
    data["choices"][0]["message"]["content"] = '{"category":"private-generated-text"}'
    result = run(lambda request: wire_response(data), payload=request)
    for value in (repr(result), caplog.text):
        assert "private-generated-text" not in value
        assert "private-prompt-text" not in value
        assert "test-provider-key" not in value


def test_caller_cancellation_propagates_and_halts_the_run():
    budget = RunBudget(AgentConfig())

    async def handle(request):
        task = asyncio.current_task()
        assert task is not None
        task.cancel()
        await asyncio.sleep(0)
        return wire_response(response())

    with pytest.raises(asyncio.CancelledError):
        run(handle, budget=budget)
    assert budget.model_calls == 1 and budget.halted_reason == "MODEL_USAGE_UNCONFIRMED"


def test_input_usage_cannot_borrow_unused_output_allowance():
    budget = RunBudget(AgentConfig())

    def handle(request):
        data = response()
        input_allowance = budget.reserved_tokens - command().max_output_tokens
        data["usage"] = {
            "prompt_tokens": input_allowance + 1,
            "completion_tokens": 1,
            "total_tokens": input_allowance + 2,
        }
        assert data["usage"]["total_tokens"] < budget.reserved_tokens
        return wire_response(data)

    with pytest.raises(ModelGatewayError, match="MODEL_USAGE_EXCEEDED"):
        run(handle, budget=budget)
    assert budget.halted_reason == "MODEL_USAGE_EXCEEDED"


@pytest.mark.parametrize("status", [400, 401, 429])
def test_dispatched_http_failure_halts_without_a_usage_record(status):
    budget = RunBudget(AgentConfig())
    with pytest.raises(ModelGatewayError):
        run(lambda request: httpx.Response(status), budget=budget)
    with pytest.raises(BudgetExceeded, match="MODEL_USAGE_UNCONFIRMED"):
        budget.reserve_model_call(max_tokens=1, max_cost_microusd=0)
