from unittest.mock import Mock

import pytest
from sqlalchemy import URL

from lms.core import db
from lms.core.config import Settings


def test_database_engine_is_reused_by_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(_env_file=None, database_url="postgresql://lms@postgres/lms")
    engine_factory = Mock()
    session_factory = Mock()
    monkeypatch.setattr(db, "get_settings", lambda: settings)
    monkeypatch.setattr(db, "create_engine", engine_factory)
    monkeypatch.setattr(db, "Session", session_factory)
    db.get_engine.cache_clear()
    try:
        assert db.get_engine() is engine_factory.return_value
        assert db.get_session() is session_factory.return_value
        session_factory.assert_called_once_with(engine_factory.return_value)
        engine_factory.assert_called_once_with(
            URL.create(
                "postgresql+psycopg", username="lms", host="postgres", database="lms"
            ),
            pool_pre_ping=True,
            connect_args={"connect_timeout": 2},
        )
    finally:
        db.get_engine.cache_clear()
