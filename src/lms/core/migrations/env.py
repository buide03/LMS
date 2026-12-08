from alembic import context
from sqlalchemy import Connection
from sqlalchemy.schema import CreateSchema

from lms.core.config import get_settings
from lms.core.db import SCHEMA, get_engine
from lms.core.models import Base


def include_name(name: str | None, type_: str, parent_names: dict[str, str]) -> bool:
    return type_ != "schema" or name == SCHEMA


def run_migrations(connection: Connection | None = None) -> None:
    options = (
        {"connection": connection}
        if connection is not None
        else {"url": get_settings().sqlalchemy_url, "literal_binds": True}
    )
    context.configure(
        **options,
        target_metadata=Base.metadata,
        include_schemas=True,
        include_name=include_name,
        version_table_schema=SCHEMA,
    )
    with context.begin_transaction():
        context.execute(CreateSchema(SCHEMA, if_not_exists=True))
        context.run_migrations()


if context.is_offline_mode():
    run_migrations()
else:
    with get_engine().connect() as connection:
        run_migrations(connection)
