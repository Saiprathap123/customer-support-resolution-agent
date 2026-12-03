from dataclasses import dataclass, field
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Count = Annotated[int, Field(strict=True, ge=0)]


class ModelMessage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    role: Literal["system", "user", "assistant"]
    content: Annotated[str, Field(strict=True, min_length=1, max_length=8000, repr=False)]


class GenerationRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    prompt_version: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")]
    messages: Annotated[tuple[ModelMessage, ...], Field(min_length=1, max_length=12, repr=False)]
    max_output_tokens: Annotated[int, Field(strict=True, ge=32, le=2048)] = 512


class ModelUsage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore", hide_input_in_errors=True)
    prompt_tokens: Count
    completion_tokens: Count
    total_tokens: Count

    @model_validator(mode="after")
    def coherent_total(self) -> Self:
        if self.total_tokens != self.prompt_tokens + self.completion_tokens:
            raise ValueError("Inconsistent model usage")
        return self


@dataclass(frozen=True)
class GenerationResult[Output: BaseModel]:
    output: Output = field(repr=False)
    usage: ModelUsage
    model: str
    prompt_version: str
    prompt_sha256: str
    response_id: str
    estimated_cost_microusd: int
