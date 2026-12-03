import json

import pytest
from pydantic import SecretStr

from app.config import Settings
from app.harness.gateway import ModelGatewayError
from scripts import smoke_model


def test_preview_never_loads_credentials_or_calls_provider(monkeypatch, capsys):
    monkeypatch.setattr(smoke_model, "Settings", lambda: pytest.fail("Preview loaded settings"))
    assert smoke_model.main([]) == 0
    assert json.loads(capsys.readouterr().out)["mode"] == "preview"


def test_live_smoke_calls_once_and_never_prints_a_key(monkeypatch, capsys):
    calls = []
    configured = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://test:test@127.0.0.1/test",
        groq_api_key=SecretStr("private-smoke-key"),
    )
    monkeypatch.setattr(smoke_model, "Settings", lambda: configured)

    async def live(settings):
        calls.append(settings)
        return {"mode": "live", "success": True, "category": "refund"}

    monkeypatch.setattr(smoke_model, "_live", live)
    assert smoke_model.main(["--live"]) == 0
    output = capsys.readouterr().out
    assert json.loads(output)["success"] and "private-smoke-key" not in output
    assert len(calls) == 1


def test_provider_failure_is_not_retried_or_printed_raw(monkeypatch, capsys):
    monkeypatch.setattr(smoke_model, "Settings", lambda: object())
    calls = []

    async def fail(settings):
        calls.append(True)
        raise ModelGatewayError(
            "MODEL_RATE_LIMITED", retryable=True, http_status=429, retry_after_seconds=10
        )

    monkeypatch.setattr(smoke_model, "_live", fail)
    assert smoke_model.main(["--live"]) == 1
    assert "MODEL_RATE_LIMITED" in capsys.readouterr().err and len(calls) == 1
