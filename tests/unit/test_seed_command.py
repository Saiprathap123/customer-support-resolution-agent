import json

import pytest

from scripts.seed_data import main


@pytest.mark.parametrize("arguments", [[], ["--preview"]])
def test_preview_does_not_require_database_configuration(arguments, monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert main(arguments) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["mode"] == "preview"
    assert result["tables"]["tickets"] == 8
    assert len(result["scenarios"]) == 8


def test_invalid_configuration_does_not_expose_its_values(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_URL", "invalid-url-containing-secret-db-password")
    assert main(["--apply"]) == 2
    output = capsys.readouterr()
    assert "configuration" in output.err.lower()
    assert "secret-db-password" not in output.err + output.out


def test_unreadable_encoding_returns_a_redacted_configuration_error(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("DATABASE_URL=secret-config-value", encoding="utf-16")
    assert main(["--apply"]) == 2
    output = capsys.readouterr()
    assert "configuration" in output.err.lower()
    assert "secret-config-value" not in output.err + output.out


def test_connection_failure_is_reported_without_credentials(monkeypatch, capsys):
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg://demo:secret-db-password@127.0.0.1:1/test"
    )
    monkeypatch.setenv("DATABASE_CONNECT_TIMEOUT_SECONDS", "1")
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    assert main(["--apply"]) == 1
    output = capsys.readouterr()
    assert "SEED_FAILED" in output.err
    assert "secret-db-password" not in output.err + output.out
