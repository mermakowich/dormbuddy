from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session

from .config import get_settings


class Base(DeclarativeBase):
    pass


@lru_cache
def get_engine():
    return create_engine(
        get_settings().database_url, pool_pre_ping=True, isolation_level="READ COMMITTED",
        pool_size=8, max_overflow=4, pool_timeout=5, pool_recycle=900,
        connect_args={"connect_timeout": 4}, hide_parameters=True,
    )


def database():
    with Session(get_engine()) as session:
        yield session
