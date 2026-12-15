"""Check missing-price warnings without calling providers or the database."""

import logging
from decimal import Decimal

import pytest

from lms.core.config import Settings
from lms.core.llm import usage
from lms.core.llm.errors import FailureUsage
from lms.core.llm.types import Usage


@pytest.fixture
def pricing(monkeypatch):
    settings = Settings(
        _env_file=None,
        llm_pricing={
            "anthropic": {
                "input_per_mtok": 0,
                "output_per_mtok": 0,
                "cache_read_per_mtok": 0,
                "cache_creation_5m_per_mtok": 0,
                "cache_creation_1h_per_mtok": 0,
            },
            "openai": {},
        },
    )
    monkeypatch.setattr(usage, "get_settings", lambda: settings)
    monkeypatch.setattr(usage, "_unpriced_providers", set())
    return settings.llm_pricing


def _outcome(provider):
    return FailureUsage(
        provider,
        "configured-model",
        "request-id",
        "end_turn",
        Usage(
            input_tokens=100,
            output_tokens=50,
            cache_read_input_tokens=10,
            cache_creation_input_tokens=20,
            cache_creation_long_ttl_input_tokens=5,
        ),
    )


def test_missing_pricing_warns_once_per_provider(pricing, caplog):
    with caplog.at_level(logging.WARNING, logger=usage.__name__):
        for provider in ("openai", "anthropic", "openai", "anthropic"):
            for batch_id in (None, "batch-id"):
                row = usage.usage_values("ocr", _outcome(provider), None, batch_id)
                assert row["cost_usd_est"] == Decimal(0)
    assert [record.message for record in caplog.records] == [
        "LLM_PRICING is not configured for provider=openai; cost_usd_est=0",
        "LLM_PRICING is not configured for provider=anthropic; cost_usd_est=0",
    ]


@pytest.mark.parametrize(
    ("provider", "rate"),
    [
        ("anthropic", "input_per_mtok"),
        ("anthropic", "output_per_mtok"),
        ("anthropic", "cache_read_per_mtok"),
        ("anthropic", "cache_creation_5m_per_mtok"),
        ("anthropic", "cache_creation_1h_per_mtok"),
        ("openai", "input_per_mtok"),
        ("openai", "output_per_mtok"),
        ("openai", "cache_read_per_mtok"),
        ("openai", "cache_creation_30m_per_mtok"),
        ("openai", "cache_creation_12h_per_mtok"),
    ],
)
def test_configured_pricing_does_not_warn(pricing, caplog, provider, rate):
    setattr(getattr(pricing, provider), rate, Decimal(1))
    with caplog.at_level(logging.WARNING, logger=usage.__name__):
        row = usage.usage_values("ocr", _outcome(provider), None)
    assert row["cost_usd_est"] > 0
    assert not caplog.records


@pytest.mark.parametrize(
    ("short_rate", "long_rate", "expected"),
    [(None, None, "0.00061"), (0, 8, "0.00061"), (3, 8, "0.000655")],
)
def test_openai_cache_write_rates_default_to_input(
    pricing, short_rate, long_rate, expected
):
    prices = pricing.openai
    prices.input_per_mtok = Decimal(2)
    prices.output_per_mtok = Decimal(7)
    prices.cache_read_per_mtok = Decimal(2)
    prices.cache_creation_30m_per_mtok = (
        None if short_rate is None else Decimal(short_rate)
    )
    prices.cache_creation_12h_per_mtok = (
        None if long_rate is None else Decimal(long_rate)
    )
    row = usage.usage_values("tutor_chat", _outcome("openai"), None)
    batch_row = usage.usage_values("ocr", _outcome("openai"), None, "batch")
    assert row["cost_usd_est"] == Decimal(expected)
    assert batch_row["cost_usd_est"] == Decimal(expected) / 2
