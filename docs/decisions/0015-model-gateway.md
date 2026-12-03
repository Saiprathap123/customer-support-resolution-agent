# ADR 0015: Bounded Groq structured generation

2026-12-03: before implementation the user received the gateway what/why/how briefing
and authorized proceeding. This slice implements the gateway and one synthetic live
smoke command; retrieval, LangGraph and hosted trace export remain separate components.

- Reuse HTTPX for async HTTPS to the fixed Groq chat-completions endpoint. No SDK,
  automatic retry, redirect, environment proxy, model fallback or financial/database code.
- Initially support only the configured GPT-OSS 20B baseline. It is a candidate for
  later evaluation, not an established best model. Unknown models fail locally.
- Require a closed Pydantic output schema: root object, all object properties required,
  additionalProperties false. Ask for strict JSON Schema output, then validate locally
  again. Refusals, tool calls, truncated output and unsupported schemas are failures.
- Reserve input-envelope estimate plus full completion allowance and conservative cost
  before sending. Estimate input from serialized UTF-8 request bytes plus a documented
  framing margin; it is not an exact tokenizer. Reject usage exceeding the reservation
  and halt the run when usage cannot be established. Reservations are never refunded.
- Cost reservations use configurable uncached paid-tariff estimates even on the intended
  free account. Defaults reflect the checked 20B model card (input $0.17/output $0.36
  per million tokens). These estimates cannot enforce a provider account's billing cap;
  no paid fallback is introduced, and provider account limits remain authoritative.
- Bound message/request/response sizes, socket timeouts and total asynchronous call time
  by the remaining run deadline. The gateway cannot interrupt arbitrary sync code; its
  own network path is async and cancellation-aware.
- Validate exactly one assistant completion, matching model, stop finish reason, required
  integer usage and usage totals. Request hidden reasoning; never return private reasoning.
- Errors expose stable codes/status/retry-after metadata only, never provider bodies,
  raw validation errors, prompts or credentials. A transient error is not automatic retry
  authorization: each new attempt needs a fresh reservation and a usable run budget.
  Every dispatched HTTP failure halts its run without a usage record; prompt and output
  usage must each fit their separate allowances, as well as the combined reservation.
- Tests and CI use fake transport. Smoke preview makes no calls; --live makes one
  schema-constrained fictional classification request using the ignored local .env key.

Sources checked 2026-12-03: [API reference](https://console.groq.com/docs/api-reference),
[strict outputs](https://console.groq.com/docs/structured-outputs),
[model card/pricing](https://console.groq.com/docs/model/openai/gpt-oss-20b),
[error codes](https://console.groq.com/docs/errors).
