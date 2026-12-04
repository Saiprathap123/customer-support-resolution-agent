import pytest
from pydantic import ValidationError

from app.config import Settings


@pytest.mark.parametrize("url", ["sqlite:///test.db", "postgresql://localhost/test", "invalid"])
def test_rejects_unsupported_database_configuration(settings: Settings, url: str) -> None:
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings(_env_file=None, database_url=url, langfuse_enabled=False)


def test_credentials_are_redacted(settings: Settings) -> None:
    configured = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://user:secret-db-password@localhost/test",
        langfuse_enabled=True,
        langfuse_public_key="public",
        langfuse_secret_key="secret-trace-key",
        groq_api_key="secret-model-key",
    )
    for rendered in (repr(configured), configured.model_dump_json()):
        assert "secret-db-password" not in rendered
        assert "secret-trace-key" not in rendered
        assert "secret-model-key" not in rendered
    assert configured.groq_api_key.get_secret_value() == "secret-model-key"


def test_configuration_error_does_not_render_provider_key(settings):
    with pytest.raises(ValidationError) as error:
        Settings(
            _env_file=None,
            database_url=settings.database_url,
            auth0_domain="bad",
            groq_api_key="secret-model-key",
        )
    assert "secret-model-key" not in str(error.value)


@pytest.mark.parametrize(
    "values",
    [
        {"groq_timeout_seconds": 0},
        {"groq_timeout_seconds": 31},
        {"groq_input_cost_microusd_per_million": -1},
        {"groq_output_cost_microusd_per_million": -1},
    ],
)
def test_gateway_configuration_limits_are_validated(settings, values):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url=settings.database_url, **values)


def test_enabled_langfuse_requires_credentials(settings: Settings) -> None:
    with pytest.raises(ValidationError, match="Langfuse credentials"):
        Settings(
            _env_file=None,
            database_url=settings.database_url,
            langfuse_enabled=True,
            langfuse_public_key="",
            langfuse_secret_key="",
        )


@pytest.mark.parametrize(
    "origin",
    [
        "https://example.com",
        "http://example.com:8010",
        "http://127.0.0.1:8010/path",
        "http://user:pass@127.0.0.1:8010",
        "http://127.0.0.1:0",
    ],
)
def test_refund_provider_configuration_is_loopback_only(settings, origin):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url=settings.database_url, mock_provider_base_url=origin)


def test_environment_can_configure_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:password@localhost/support")
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    settings = Settings(_env_file=None)
    assert settings.database_url.get_secret_value().endswith("/support")


@pytest.mark.parametrize(
    "origin",
    [
        "http://example.test",
        "https://user:password@example.test",
        "https://example.test/path",
        "https://example.test?q=x",
    ],
)
def test_langfuse_credentials_cannot_be_sent_to_unsafe_origins(settings, origin):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url=settings.database_url, langfuse_base_url=origin)


@pytest.mark.parametrize(
    "configuration",
    [
        {"auth0_domain": "test.us.auth0.com"},
        {"auth0_audience": "https://support-resolution.example/api"},
        {"auth0_client_id": "public-client"},
        {"auth0_domain": "https://test.us.auth0.com", "auth0_audience": "https://example.test/api"},
        {"auth0_domain": "test.us.auth0.com/path", "auth0_audience": "https://example.test/api"},
        {"auth0_domain": "localhost:8000", "auth0_audience": "https://example.test/api"},
        {
            "auth0_domain": "test.us.auth0.com.attacker.invalid",
            "auth0_audience": "https://example.test/api",
        },
        {
            "auth0_domain": "test.us.auth0.com",
            "auth0_audience": "https://test.us.auth0.com/api/v2/",
        },
        {"auth0_domain": "test.us.auth0.com", "auth0_audience": "not-a-uri"},
    ],
)
def test_invalid_auth0_configuration_is_rejected(settings, configuration):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url=settings.database_url, **configuration)


@pytest.mark.parametrize("audience", ["https://", "https:///api", "https://?query"])
def test_audience_requires_a_hostname(settings, audience):
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url=settings.database_url,
            auth0_domain="test.us.auth0.com",
            auth0_audience=audience,
        )
