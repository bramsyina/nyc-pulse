"""How Alembic connects to our database. Used by every migration run.

The URL comes from the Alembic config when nyc_pulse.migrate (or a test) sets
it, and otherwise from .env, like the rest of the app.
"""

from alembic import context
from sqlalchemy import create_engine

from nyc_pulse.config import database_url, normalize_database_url
from nyc_pulse.db import Base, UTCDateTime

config = context.config


def render_item(type_, obj, autogen_context):
    """Write our UTCDateTime columns as a plain DateTime(timezone=True).

    The database only sees a datetime column; the UTC checks are Python code.
    This keeps migrations independent of our own code, which may change.
    """
    if type_ == "type" and isinstance(obj, UTCDateTime):
        return "sa.DateTime(timezone=True)"
    return False


def run_migrations() -> None:
    url = normalize_database_url(config.get_main_option("sqlalchemy.url") or database_url())
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            render_item=render_item,
            # SQLite can't ALTER most things; "batch" mode rebuilds the table instead.
            render_as_batch=connection.dialect.name == "sqlite",
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run_migrations()
