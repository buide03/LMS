from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, BaseModel, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL, make_url

Effort = Literal["low", "medium", "high"]
ProviderName = Literal["anthropic", "openai"]

DEFAULT_TASK_EFFORTS: dict[str, Effort] = {
    "ocr": "medium",
    "question_extraction": "medium",
    "question_extract": "medium",
    "question_solve": "high",
    "question_solve_check": "high",
    "answer_equivalence": "low",
    "kc": "high",
    "kc_extract": "high",
    "tutor_chat": "low",
    "tutor_explain": "medium",
    "input_guard": "low",
    "memory_summary": "low",
    "memory_writer": "low",
    "teacher_report": "medium",
    "analytics_report": "medium",
    "eval_judge": "medium",
    "online_judge": "low",
}


class TokenPricing(BaseModel):
    """Estimated USD per million tokens and the batch rate multiplier."""

    input_per_mtok: Decimal = Field(Decimal(0), ge=0)
    output_per_mtok: Decimal = Field(Decimal(0), ge=0)
    cache_read_per_mtok: Decimal = Field(Decimal(0), ge=0)
    batch_multiplier: Decimal = Field(Decimal("0.5"), ge=0, le=1)


class LLMPricing(TokenPricing):
    """Rates for the default Anthropic model."""

    input_per_mtok: Decimal = Field(Decimal(4), ge=0)
    output_per_mtok: Decimal = Field(Decimal(20), ge=0)
    cache_creation_5m_per_mtok: Decimal = Field(Decimal(5), ge=0)
    cache_creation_1h_per_mtok: Decimal = Field(Decimal(8), ge=0)
    cache_read_per_mtok: Decimal = Field(Decimal("0.20"), ge=0)


class OpenAIPricing(TokenPricing):
    """No rates are assumed for an operator-selected OpenAI model."""

    cache_creation_30m_per_mtok: Decimal | None = Field(None, ge=0)
    cache_creation_12h_per_mtok: Decimal | None = Field(None, ge=0)


class ProviderPricing(BaseModel):
    anthropic: LLMPricing = Field(default_factory=LLMPricing)
    openai: OpenAIPricing = Field(default_factory=OpenAIPricing)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        populate_by_name=True,
    )

    database_url: SecretStr | None = None
    postgres_host: str = "localhost"
    postgres_db: str = "lms"
    postgres_user: str = "lms"
    postgres_password: SecretStr | None = None
    redis_url: str = "redis://localhost:6379/0"
    aitutor_jwt_secret: SecretStr | None = None
    moodle_url: str = "http://localhost"
    moodle_ws_url: str | None = None
    moodle_ws_token: SecretStr | None = None
    analytics_admin_email: str | None = None
    analytics_email_dir: Path = Path("data/analytics-mail")
    analytics_require_critical_approval: bool = False
    smtp_host: str | None = None
    smtp_port: int = Field(587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str = "analytics@example.invalid"
    smtp_starttls: bool = True
    tutor_lesson_pack_dir: Path = Path("lesson_packs")
    tutor_daily_token_budget: int = Field(200_000, gt=0)
    tutor_cache_read_token_percent: int = Field(100, ge=0, le=100)
    tutor_memory_enabled: bool = True
    tutor_memory_tools: Literal["on", "off"] = "on"
    tutor_memory_prompt: Literal["on", "off"] = "on"
    tutor_profile_empty_block: Literal["on", "off"] = "on"
    tutor_escalation_retry_enabled: bool = True
    reading_current_section_min_score: float = Field(0.7, ge=0, le=1)
    rag_warmup: bool = False
    rag_rerank_candidates: int = Field(20, gt=0)
    rag_torch_num_threads: int = Field(2, gt=0)
    rag_max_concurrency: int = Field(2, gt=0)
    rag_queue_timeout_s: float = Field(0.5, gt=0, allow_inf_nan=False)
    trace_enabled: bool = True
    trace_sample_rate: float = Field(1.0, ge=0, le=1)
    trace_capture_content: bool = False
    tutor_online_judge_rate: float = Field(0.05, ge=0, le=1)
    trace_judge_min_pass_rate: float = Field(0.8, ge=0, le=1)
    trace_judge_min_samples: int = Field(5, ge=1)
    otel_exporter_otlp_traces_endpoint: str = ""
    phoenix_base_url: str = ""
    phoenix_api_key: SecretStr | None = None
    trace_guard_fail_closed_threshold: int = Field(3, ge=0)
    trace_guard_fallback_multiplier: float = Field(2.0, gt=1, allow_inf_nan=False)
    trace_guard_fallback_min_increase: float = Field(0.05, gt=0, le=1)
    trace_agent_error_rate: float = Field(0.2, ge=0, le=1)
    trace_agent_min_runs: int = Field(5, ge=1)
    trace_daily_cost_alert_usd: Decimal = Field(Decimal(0), ge=0, allow_inf_nan=False)
    lms_data_dir: Path = Path("data")
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = Field(
        "claude-opus-5-5",
        validation_alias=AliasChoices("ANTHROPIC_MODEL", "LLM_MODEL"),
    )
    openai_api_key: SecretStr | None = None
    openai_model: str | None = None
    llm_default_provider: ProviderName = "anthropic"
    llm_provider_by_task: dict[str, ProviderName] = Field(default_factory=dict)
    llm_cross_provider_fallback: bool = False
    llm_effort_by_task: dict[str, Effort] = Field(default_factory=dict)
    llm_pricing: ProviderPricing = Field(default_factory=ProviderPricing)

    @field_validator("llm_pricing", mode="before")
    @classmethod
    def accept_legacy_pricing(cls, value: object) -> object:
        if isinstance(value, dict) and value.keys() <= LLMPricing.model_fields.keys():
            return {"anthropic": value}
        return value

    @property
    def sqlalchemy_url(self) -> URL:
        if self.database_url:
            url = make_url(self.database_url.get_secret_value())
            if url.drivername == "postgresql":
                return url.set(drivername="postgresql+psycopg")
            return url
        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value()
            if self.postgres_password
            else None,
            host=self.postgres_host,
            database=self.postgres_db,
        )

    def effort_for(self, task: str) -> Effort:
        return self.llm_effort_by_task.get(
            task, DEFAULT_TASK_EFFORTS.get(task, "medium")
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
