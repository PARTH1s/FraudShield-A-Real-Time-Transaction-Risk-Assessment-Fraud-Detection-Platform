"""Alembic environment.

We use Alembic only to version and apply migrations. Every migration is hand-written SQL
run through `op.execute(...)`; there are no ORM models and no autogenerate.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.core.config import get_settings

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def _alembic_url(url: str) -> str:
    """The app uses a plain `postgresql://` URL for psycopg. Alembic runs on SQLAlchemy,
    which needs to be told to use the psycopg 3 driver."""
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url.removeprefix("postgresql://")
    return url


# Tests pass the URL in explicitly; otherwise use the app settings (DATABASE_URL).
config.set_main_option(
    "sqlalchemy.url",
    _alembic_url(config.get_main_option("sqlalchemy.url") or get_settings().database_url),
)


def run_migrations_offline() -> None:
    """`alembic upgrade head --sql` prints the SQL instead of running it."""
    context.configure(url=config.get_main_option("sqlalchemy.url"), literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
