from collections.abc import Iterator

from sqlalchemy import inspect, text
from sqlmodel import Session, SQLModel, create_engine

from .config import settings

engine = create_engine(settings.database_url, connect_args={"check_same_thread": False})


def init_db() -> None:
    from . import models  # noqa: F401  (registers tables)

    SQLModel.metadata.create_all(engine)
    _add_missing_columns()


# Columns added after the first release, so older databases get them too.
_NEW_COLUMNS = {
    "interviewsession": {
        "language": "VARCHAR NOT NULL DEFAULT 'cpp'",
        "user_id": "VARCHAR",
        "created_at": "DATETIME",
    },
}


def _add_missing_columns() -> None:
    have = inspect(engine)
    with engine.begin() as conn:
        for table, columns in _NEW_COLUMNS.items():
            existing = {c["name"] for c in have.get_columns(table)}
            for name, ddl in columns.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def get_db() -> Iterator[Session]:
    with Session(engine) as db:
        yield db
