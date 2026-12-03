import json

import pytest

from scripts.evaluate_retrieval import main


def test_preview_loads_packaged_cases_without_database_or_credentials(monkeypatch, capsys):
    monkeypatch.setattr(
        "scripts.evaluate_retrieval.create_engine",
        lambda *a, **k: pytest.fail("Preview opened database"),
    )
    assert main([]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["cases"] == 26 and result["mode"] == "preview" and result["provider_calls"] == 0


@pytest.mark.parametrize(
    "url", [None, "postgresql+psycopg://secret:password@127.0.0.1/support", "sqlite:///prod.db"]
)
def test_run_requires_explicit_postgres_test_database_and_redacts_errors(monkeypatch, capsys, url):
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    if url:
        monkeypatch.setenv("TEST_DATABASE_URL", url)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://secret:password@127.0.0.1/support")
    monkeypatch.setattr(
        "scripts.evaluate_retrieval.create_engine",
        lambda *a, **k: pytest.fail("Unsafe configuration opened database"),
    )
    assert main(["--run"]) == 2
    output = capsys.readouterr()
    assert "password" not in output.err and "secret" not in output.err
    assert "TEST_DATABASE_URL" in output.err


def test_invalid_repeat_count_is_rejected_before_connecting(monkeypatch):
    monkeypatch.setattr(
        "scripts.evaluate_retrieval.create_engine",
        lambda *a, **k: pytest.fail("Invalid repeats opened database"),
    )
    with pytest.raises(SystemExit) as exc:
        main(["--run", "--repeats", "1"])
    assert exc.value.code == 2
