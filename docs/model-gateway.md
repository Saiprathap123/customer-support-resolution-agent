# Model gateway: the first real model call

The harness controls the run's tools and budgets. The gateway sends one model request
and returns a validated typed result. It has no database access, financial tools, agent
endpoint or automatic retry. Policy retrieval and LangGraph integration follow next.

## Run it yourself

The default command is offline and does not load credentials:

```powershell
uv sync --locked
uv run --locked python -m scripts.smoke_model
```

Your Groq key belongs only in ignored `.env`:

```dotenv
GROQ_API_KEY=your_key
GROQ_MODEL=openai/gpt-oss-20b
```

Explicitly invoke one fictional classification request:

```powershell
uv run --locked python -m scripts.smoke_model --live
```

Expected: success true, category refund, model ID, prompt version/hash, reported token
usage, call count one and an estimated tariff cost. No customer data, payment operation,
database connection or hosted trace is involved. Backend startup makes no model calls.

Preview works without a database or provider key. Live mode validates application
configuration but does not connect to PostgreSQL. CI and normal tests use fake transport;
they never require a real provider key. Only this explicitly requested live command
sends the fixed synthetic sentence.

## What is enforced

- Fixed verified HTTPS origin, redirects/proxies disabled, no SDK or automatic retry.
- Closed JSON Schema: object outputs, all properties required, additionalProperties false.
  Pydantic validates returned JSON again. Nullable fields must still be required.
- Bounded messages, 32 KiB request and 128 KiB raw response; compressed responses rejected.
- Full async request deadline limited by both configured timeout and remaining run time.
- Budget reservation before dispatch, retained after failure, timeout or cancellation.
  Unknown/excess usage halts the run. HTTP failures also halt because no usage record is
  available. Transient conditions expose retry metadata for a later explicitly authorized
  new run; they never perform another request or bypass the stopped run's budget.
- Matching model, exactly one assistant result, stop reason and coherent integer usage.
  Refusals, tool calls, truncated responses, duplicate JSON keys, invalid types and extra
  output fields cannot become usable model output. Private reasoning is not returned.
- Keys/prompts/model text are omitted from default representations and gateway logs.
  Errors contain codes/status/retry-after only. The caller must still decide which
  synthetic or appropriately redacted data may be sent to a provider.

## Limits and costs

Input tokens are conservatively estimated from serialized UTF-8 request bytes plus a
1,024-token framing margin, including the schema. This is not an exact tokenizer or
guarantee about provider internals. Reported usage above the reserved envelope is rejected
and halts further actions, but a request that already ran cannot be undone.

`GROQ_TIMEOUT_SECONDS` defaults to 10. Cost reservations use configurable uncached paid
tariff estimates even though the intended account is free. Defaults are 170000 input
and 360000 output micro-USD per million tokens, checked against the [model card](https://console.groq.com/docs/model/openai/gpt-oss-20b)
on 2026-12-03. They are estimates, not invoices or provider billing caps. Review the
provider's own spend/rate settings before enabling paid usage; no paid fallback exists.

The smoke uses one call, a 512-token completion allowance, a 15-second run deadline and
a 1,000-micro-USD estimated-cost reservation cap. Budget reservations are intentionally
conservative and are not refunded when usage is lower or unknown.

Supported model is currently only `openai/gpt-oss-20b`. It is still an evaluation
candidate. A successful schema-constrained classification proves transport/format handling;
held-out support cases must establish business usefulness before agent rollout.

Sources: [strict structured outputs](https://console.groq.com/docs/structured-outputs),
[API fields](https://console.groq.com/docs/api-reference), [errors](https://console.groq.com/docs/errors).

Verified 2026-12-03: one live synthetic request returned category refund, 169 input and
26 completion tokens. This is a connectivity/format smoke result, not a held-out agent
evaluation. Regression and packaging verification: commit 3e3bd7e, CI run 47049643994,
428 tests. No live provider calls run in CI.
