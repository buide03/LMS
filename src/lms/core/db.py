from functools import lru_cache

from sqlalchemy import Engine, MetaData, create_engine
from sqlalchemy.orm import DeclarativeBase, Session

from lms.core.config import get_settings

SCHEMA = "aitutor"


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA)


@lru_cache
def get_engine() -> Engine:
    return create_engine(
        get_settings().sqlalchemy_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 2},
    )


def get_session() -> Session:
    return Session(get_engine())
