from pydantic import BaseModel, ConfigDict, Field, SecretStr


class LlmProvider(BaseModel):
    """An OpenAI-compatible chat completions endpoint with forced tool calls."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    base_url: str = Field(min_length=1)
    api_key: SecretStr
    model: str = Field(min_length=1)
    timeout: float | None = Field(default=None, gt=0)

    @property
    def endpoint(self) -> str:
        return f"{self.base_url.rstrip('/')}/chat/completions"
