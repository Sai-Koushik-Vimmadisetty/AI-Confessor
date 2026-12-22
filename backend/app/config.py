"""Settings, read from environment variables (or a local .env file)."""

from functools import cached_property
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ProviderName = Literal["anthropic", "openai", "mock"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    # --- Language model -----------------------------------------------------
    # Empty means: Anthropic if its key is set, else OpenAI, else mock.
    llm_provider: Literal["", "anthropic", "openai", "mock"] = ""
    # Tried when the main provider fails before its first word.
    llm_fallback: Literal["", "anthropic", "openai", "mock"] = ""
    llm_max_tokens: int = Field(2048, ge=64, le=16_000)
    llm_first_token_timeout_s: float = Field(20.0, gt=0)

    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-sonnet-5-6"
    # Lower effort means a quicker first word. Set to "none" for models without it.
    anthropic_effort: Literal["none", "low", "medium", "high"] = "low"

    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-4o"
    # Any OpenAI-compatible server, e.g. http://localhost:11434/v1 for Ollama.
    openai_base_url: str | None = None

    # Shape of the mock model's stream. The latency benchmark sets these.
    mock_first_token_ms: int = 150
    mock_tokens_per_second: float = 40.0

    # --- Speech -------------------------------------------------------------
    stt_provider: Literal["moonshine", "vosk", "none"] = "moonshine"
    tts_provider: Literal["piper", "edge", "none"] = "piper"
    speech_model_dir: str = "models"
    stt_threads: int = Field(2, ge=1, le=16)
    tts_threads: int = Field(1, ge=1, le=16)
    piper_speaker: int = Field(0, ge=0, le=903)
    edge_voice: str = "en-US-AriaNeural"

    # --- Turn taking (hands-free mode) ---------------------------------------
    vad_threshold: float = Field(0.5, gt=0, lt=1)
    # Silence that ends a turn when the sentence sounds finished...
    endpoint_ms: int = Field(700, ge=200, le=5000)
    # ...and when it trails off ("and then I...").
    endpoint_unfinished_ms: int = Field(1600, ge=200, le=10_000)
    # Speech needed to interrupt a reply. Higher ignores more coughs and echo.
    barge_in_ms: int = Field(320, ge=64, le=2000)

    # --- Conversation ---------------------------------------------------------
    max_history_messages: int = Field(40, ge=2)
    max_history_chars: int = Field(24_000, ge=1000)
    # How long a dropped connection can come back to its conversation.
    session_ttl_s: int = Field(600, ge=0)
    support_region: Literal["US", "GB", "IN", "INTL"] = "US"

    # --- Limits -----------------------------------------------------------------
    # Extra origins allowed to open the socket. Same-origin always is.
    allowed_origins: str = ""
    access_code: SecretStr | None = None
    max_sessions: int = Field(50, ge=1)
    max_sessions_per_ip: int = Field(5, ge=1)
    turns_per_minute_per_ip: int = Field(20, ge=1)
    # Whole-server cap on model calls per UTC day. 0 turns it off.
    daily_turn_limit: int = Field(0, ge=0)
    idle_timeout_s: int = Field(900, ge=30)

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @field_validator("anthropic_api_key", "openai_api_key", "access_code")
    @classmethod
    def _blank_is_unset(cls, value: SecretStr | None) -> SecretStr | None:
        return value if value and value.get_secret_value().strip() else None

    @cached_property
    def origins(self) -> frozenset[str]:
        parts = (o.strip().rstrip("/").lower() for o in self.allowed_origins.split(","))
        return frozenset(o for o in parts if o)

    def provider_ready(self, name: ProviderName) -> bool:
        if name == "anthropic":
            return self.anthropic_api_key is not None
        if name == "openai":
            return self.openai_api_key is not None or bool(self.openai_base_url)
        return True

    @property
    def provider(self) -> ProviderName:
        if self.llm_provider:
            return self.llm_provider
        for name in ("anthropic", "openai"):
            if self.provider_ready(name):
                return name
        return "mock"

    def model_for(self, name: ProviderName) -> str:
        return {
            "anthropic": self.anthropic_model,
            "openai": self.openai_model,
            "mock": "mock",
        }[name]
