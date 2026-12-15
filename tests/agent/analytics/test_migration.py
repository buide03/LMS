from io import StringIO

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory

from lms.core.db import Base


def test_analytics_migration_up_and_down_compile_for_postgres():
    migration = ScriptDirectory.from_config(Config("alembic.ini")).get_revision(
        "20261215_08"
    )
    assert migration.down_revision == "20261215_07"
    output = StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "output_buffer": output}
    )
    with Operations.context(context):
        migration.module.upgrade()
        migration.module.downgrade()
    sql = output.getvalue()
    tables = (
        "analytics_run",
        "analytics_run_step",
        "alert_history",
        "notification_outbox",
        "report_archive",
        "teacher_preferences",
        "run_pseudonym",
        "metric_snapshot",
        "intervention_log",
    )
    for name in tables:
        assert f"CREATE TABLE aitutor.{name} (" in sql
        assert f"DROP TABLE aitutor.{name};" in sql
        assert f"aitutor.{name}" in Base.metadata.tables
    assert "UNIQUE (courseid, run_date, run_type)" in sql
    assert "UNIQUE (run_id, teacher_id, channel, alert_key)" in sql
    assert "PRIMARY KEY (idempotency_key)" in sql
    assert sql.index("DROP TABLE aitutor.notification_outbox;") < sql.index(
        "DROP TABLE aitutor.analytics_run;"
    )
