"""Bring the database up to date:  python -m nyc_pulse.migrate

Database migrations are small numbered scripts in nyc_pulse/migrations/versions/,
each one a change to the tables (add a table, add a column, ...). The database
remembers which ones it already has (in the table alembic_version), so running
this again is safe: it only applies what's new.

Docker runs this before the website and fetcher start; the fetcher also runs
it when it starts, so on your own PC you never have to think about it.
"""

import logging

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from nyc_pulse.config import PROJECT_ROOT, database_url, normalize_database_url

MIGRATIONS = PROJECT_ROOT / "nyc_pulse" / "migrations"
BASELINE = "0001"  # the tables as they were before we used migrations (Week 2a)

log = logging.getLogger("nyc_pulse.migrate")


def alembic_config(url: str) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    # ConfigParser treats % specially, and passwords may contain one.
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


def upgrade_database(url: str | None = None) -> None:
    """Apply every migration the database doesn't have yet."""
    url = normalize_database_url(url or database_url())
    config = alembic_config(url)

    # A database made by Week 2a code already has the baseline tables, but no
    # record of it. Mark it as "at the baseline" so we don't create them twice.
    engine = create_engine(url)
    try:
        tables = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    if "fetch_runs" in tables and "alembic_version" not in tables:
        log.warning("existing database without migration history: marking it as baseline %s", BASELINE)
        command.stamp(config, BASELINE)

    command.upgrade(config, "head")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    upgrade_database()
    print("Database is up to date.")


if __name__ == "__main__":
    main()
