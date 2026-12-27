from collections.abc import Callable, Iterator
from io import StringIO
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine, create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.schema import CreateSchema, DropSchema

from lms.core.config import get_settings
from lms.core.db import SCHEMA
from lms.core.tracing import persistence


@pytest.fixture(autouse=True)
def command_traces(request, monkeypatch):
    """Collect completed command traces without connecting to external services."""
    traces = []
    if request.node.get_closest_marker("db") is None:
        monkeypatch.setattr(persistence, "export_trace", traces.append)
        monkeypatch.setattr(persistence, "persist_trace", lambda session, trace: True)
    return traces


@pytest.fixture(scope="session")
def postgres_engine() -> Iterator[Engine]:
    settings = get_settings()
    engine = create_engine(settings.sqlalchemy_url, connect_args={"connect_timeout": 2})
    try:
        try:
            with engine.connect():
                pass
        except OperationalError:
            if settings.database_url is not None:
                raise
            pytest.skip("PostgreSQL không khả dụng. Đặt DATABASE_URL để chạy test DB.")
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def revisions() -> ScriptDirectory:
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "src/lms/core/migrations"))
    return ScriptDirectory.from_config(config)


@pytest.fixture
def pg_schema() -> str:
    return f"test_{uuid4().hex}"


@pytest.fixture
def scratch_engine(postgres_engine: Engine, pg_schema: str) -> Iterator[Engine]:
    with postgres_engine.begin() as conn:
        conn.execute(CreateSchema(pg_schema))
    try:
        yield postgres_engine.execution_options(
            schema_translate_map={SCHEMA: pg_schema}
        )
    finally:
        with postgres_engine.begin() as conn:
            conn.execute(DropSchema(pg_schema, cascade=True))


@pytest.fixture
def pg_connection(scratch_engine: Engine) -> Iterator[Connection]:
    # Keep migration checks and their ORM writes in one rollback-only transaction.
    with scratch_engine.connect() as conn:
        conn.begin()
        yield conn


@pytest.fixture
def migrate_scratch(pg_schema: str) -> Callable[..., None]:
    def migrate(conn: Connection, *operations: Callable[[], None]) -> None:
        # Historical ALTER TABLE and view statements can bypass schema_translate_map.
        output = StringIO()
        context = MigrationContext.configure(
            dialect=conn.dialect, opts={"as_sql": True, "output_buffer": output}
        )
        with Operations.context(context):
            for operation in operations:
                operation()
        conn.exec_driver_sql(output.getvalue().replace(f"{SCHEMA}.", f"{pg_schema}."))

    return migrate
