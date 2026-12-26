from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from lms.core.config import DEFAULT_TASK_EFFORTS, Settings


def test_tutor_cache_read_token_percent(monkeypatch: pytest.MonkeyPatch) -> None:
    name = "TUTOR_CACHE_READ_TOKEN_PERCENT"
    monkeypatch.delenv(name, raising=False)
    assert Settings(_env_file=None).tutor_cache_read_token_percent == 100
    monkeypatch.setenv(name, "0")
    assert Settings(_env_file=None).tutor_cache_read_token_percent == 0
    monkeypatch.setenv(name, "101")
    with pytest.raises(ValidationError, match="tutor_cache_read_token_percent"):
        Settings(_env_file=None)


def test_reading_current_section_min_score(monkeypatch: pytest.MonkeyPatch) -> None:
    name = "READING_CURRENT_SECTION_MIN_SCORE"
    monkeypatch.delenv(name, raising=False)
    assert Settings(_env_file=None).reading_current_section_min_score == 0.7
    monkeypatch.setenv(name, "0.72")
    assert Settings(_env_file=None).reading_current_section_min_score == 0.72
    monkeypatch.setenv(name, "1.01")
    with pytest.raises(ValidationError, match="reading_current_section_min_score"):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    "field",
    ["tutor_memory_tools", "tutor_memory_prompt", "tutor_profile_empty_block"],
)
def test_tutor_memory_experiment_flags(monkeypatch: pytest.MonkeyPatch, field: str):
    monkeypatch.delenv(field.upper(), raising=False)
    assert getattr(Settings(_env_file=None), field) == "on"
    monkeypatch.setenv(field.upper(), "off")
    assert getattr(Settings(_env_file=None), field) == "off"
    monkeypatch.setenv(field.upper(), "invalid")
    with pytest.raises(ValidationError, match=field):
        Settings(_env_file=None)


def test_dotenv_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "DATABASE_URL",
        "REDIS_URL",
        "LLM_MODEL",
        "ANTHROPIC_MODEL",
        "ANTHROPIC_API_KEY",
        "LLM_EFFORT_BY_TASK",
        "LLM_PRICING",
    ):
        monkeypatch.delenv(name, raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "DATABASE_URL=postgresql://lms:demo@postgres/lms\n"
        "REDIS_URL=redis://redis:6379/1\n"
        "ANTHROPIC_API_KEY=example-test-key\n"
        "LLM_MODEL=example-model\n"
        'LLM_EFFORT_BY_TASK={"ocr":"high"}\n'
        'LLM_PRICING={"input_per_mtok":7}\n'
        "UNRELATED_APP_SETTING=ignored\n",
        encoding="utf-8",
    )

    settings = Settings(_env_file=dotenv)

    assert settings.sqlalchemy_url.drivername == "postgresql+psycopg"
    assert settings.sqlalchemy_url.host == "postgres"
    assert settings.redis_url == "redis://redis:6379/1"
    assert settings.anthropic_api_key.get_secret_value() == "example-test-key"
    assert settings.anthropic_model == "example-model"
    assert settings.effort_for("ocr") == "high"
    assert settings.effort_for("tutor_chat") == "low"
    assert settings.llm_pricing.anthropic.input_per_mtok == Decimal(7)
    assert settings.llm_pricing.anthropic.output_per_mtok == Decimal(20)


def test_defaults_and_database_connection_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    settings = Settings(
        _env_file=None,
        postgres_host="postgres",
        postgres_password="test:p@ss/#",
        llm_effort_by_task={},
        anthropic_model="claude-opus-5-5",
    )

    assert settings.sqlalchemy_url.password == "test:p@ss/#"
    assert settings.sqlalchemy_url.host == "postgres"
    assert settings.effort_for("unmapped_task") == "medium"
    assert {task: settings.effort_for(task) for task in DEFAULT_TASK_EFFORTS} == {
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
