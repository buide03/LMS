from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL, make_url

Effort = Literal["low", "medium", "high"]

DEFAULT_TASK_EFFORTS: dict[str, Effort] = {
    "ocr": "medium",
    "question_extraction": "medium",
    "kc": "high",
    "tutor_chat": "low",
    "tutor_explain": "medium",
    "input_guard": "low",
    "memory_summary": "low",
    "teacher_report": "medium",
    "eval_judge": "medium",
}


class LLMPricing(BaseModel):
    """Estimated USD per million tokens and the batch rate multiplier."""

    input_per_mtok: Decimal = Field(Decimal(4), ge=0)
    output_per_mtok: Decimal = Field(Decimal(20), ge=0)
    cache_creation_5m_per_mtok: Decimal = Field(Decimal(5), ge=0)
    cache_creation_1h_per_mtok: Decimal = Field(Decimal(8), ge=0)
    cache_read_per_mtok: Decimal = Field(Decimal("0.20"), ge=0)
    batch_multiplier: Decimal = Field(Decimal("0.5"), ge=0, le=1)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    database_url: SecretStr | None = None
    postgres_host: str = "localhost"
    postgres_db: str = "lms"
    postgres_user: str = "lms"
    postgres_password: SecretStr | None = None
    redis_url: str = "redis://localhost:6379/0"
    lms_data_dir: Path = Path("data")
    anthropic_api_key: SecretStr | None = None
    llm_model: str = "claude-opus-5-5"
    llm_effort_by_task: dict[str, Effort] = Field(default_factory=dict)
    llm_pricing: LLMPricing = Field(default_factory=LLMPricing)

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
