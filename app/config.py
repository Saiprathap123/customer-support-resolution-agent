import re
from functools import lru_cache
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class Settings(BaseSettings):
    """Validate deployment configuration before serving requests; redact credentials."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    environment: Literal["development", "test"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    database_url: SecretStr
    database_connect_timeout_seconds: int = Field(default=3, ge=1, le=30)
    mock_provider_base_url: str = "http://127.0.0.1:8010"
    mock_provider_timeout_seconds: float = Field(default=1, gt=0, le=30, allow_inf_nan=False)
    auth0_domain: str | None = None
    auth0_audience: str | None = None
    auth0_client_id: str | None = None
    agent_enabled: bool = False
    groq_api_key: SecretStr = SecretStr("")
    groq_model: str = Field(default="openai/gpt-oss-20b", min_length=1, max_length=100)
    groq_timeout_seconds: float = Field(default=10, gt=0, le=30, allow_inf_nan=False)
    groq_input_cost_microusd_per_million: int = Field(default=170000, ge=0, le=1000000000)
    groq_output_cost_microusd_per_million: int = Field(default=360000, ge=0, le=1000000000)
    langfuse_enabled: bool = False
    langfuse_public_key: str = ""
    langfuse_secret_key: SecretStr = SecretStr("")
    langfuse_base_url: str = "https://cloud.langfuse.com"

    @field_validator("database_url")
    @classmethod
    def postgres_url(cls, value: SecretStr) -> SecretStr:
        try:
            url = make_url(value.get_secret_value())
        except (ArgumentError, ValueError) as exc:
            raise ValueError("DATABASE_URL must be a valid PostgreSQL URL") from exc
        if url.drivername != "postgresql+psycopg" or not url.host or not url.database:
            raise ValueError("DATABASE_URL must use postgresql+psycopg with a host and database")
        return value

    @model_validator(mode="after")
    def auth0_configuration(self) -> Self:
        if bool(self.auth0_domain) != bool(self.auth0_audience):
            raise ValueError("AUTH0_DOMAIN and AUTH0_AUDIENCE must be configured together")
        if self.auth0_domain and not re.fullmatch(
            r"[a-z0-9][a-z0-9-]*(?:\.[a-z0-9][a-z0-9-]*)*\.auth0\.com", self.auth0_domain
        ):
            raise ValueError("AUTH0_DOMAIN must be an Auth0 hostname without a scheme or path")
        if self.auth0_audience and (
            not self.auth0_audience.startswith("https://")
            or not urlsplit(self.auth0_audience).hostname
            or self.auth0_audience == f"https://{self.auth0_domain}/api/v2/"
            or any(character.isspace() for character in self.auth0_audience)
        ):
            raise ValueError("AUTH0_AUDIENCE must identify the custom HTTPS API")
        if self.auth0_client_id and not self.auth0_domain:
            raise ValueError("AUTH0_CLIENT_ID requires Auth0 API configuration")
        return self

    @field_validator("mock_provider_base_url")
    @classmethod
    def mock_origin(cls, value: str) -> str:
        origin = urlsplit(value)
        if (
            origin.scheme != "http"
            or origin.hostname not in ("127.0.0.1", "localhost", "::1")
            or origin.username
            or origin.password
            or origin.path not in ("", "/")
            or origin.query
            or origin.fragment
            or origin.port == 0
        ):
            raise ValueError("Mock provider URL must be a loopback HTTP origin")
        return value

    @model_validator(mode="after")
    def langfuse_credentials(self) -> Self:
        if self.langfuse_enabled and not (
            self.langfuse_public_key and self.langfuse_secret_key.get_secret_value()
        ):
            raise ValueError("Langfuse credentials are required when enabled")
        return self

    @field_validator("langfuse_base_url")
    @classmethod
    def langfuse_origin(cls, value: str) -> str:
        origin = urlsplit(value)
        if (
            origin.scheme not in ("https", "http")
            or not origin.hostname
            or (
                origin.scheme == "http" and origin.hostname not in ("127.0.0.1", "localhost", "::1")
            )
            or origin.username
            or origin.password
            or origin.path not in ("", "/")
            or origin.query
            or origin.fragment
        ):
            raise ValueError("Langfuse URL must be an HTTPS origin or local HTTP origin")
        return value.rstrip("/")


@lru_cache
def get_settings() -> Settings:
    return Settings()
