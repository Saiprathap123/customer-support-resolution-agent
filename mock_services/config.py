from enum import StrEnum
from pathlib import Path
from typing import Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Mode(StrEnum):
    SUCCESS = "success"
    TIMEOUT = "timeout"
    DELAY = "delayed_response"
    DUPLICATE = "duplicate_request"
    ERROR = "provider_error"
    UNCERTAIN = "uncertain_refund"


class MockSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MOCK_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    state_path: Path = Path(".mock-state/providers.sqlite3")
    payments_mode: Mode = Mode.SUCCESS
    refund_lookup_mode: Mode = Mode.SUCCESS
    shipping_mode: Mode = Mode.SUCCESS
    ticketing_mode: Mode = Mode.SUCCESS
    delay_seconds: float = Field(default=0.2, ge=0, le=30, allow_inf_nan=False)
    timeout_seconds: float = Field(default=5, ge=0.01, le=30, allow_inf_nan=False)

    @model_validator(mode="after")
    def uncertainty_only_for_refunds(self) -> Self:
        if Mode.UNCERTAIN in (self.refund_lookup_mode, self.shipping_mode, self.ticketing_mode):
            raise ValueError("uncertain_refund is valid only for payment submissions")
        return self
