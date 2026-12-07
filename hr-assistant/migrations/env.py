from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool
from sqlmodel import SQLModel

import app.db.models  # noqa: F401  (registers the tables on SQLModel.metadata)
from app.core.config import get_settings

target_metadata = SQLModel.metadata
if context.config.config_file_name:
    fileConfig(context.config.config_file_name)


def run_migrations_online() -> None:
    url = get_settings().assistant_database_url.get_secret_value()
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        database = connection.exec_driver_sql("select current_database()").scalar()
        if database == "horilla_db":
            raise SystemExit("Refusing to run hr-assistant migrations against horilla_db.")
        connection.commit()  # end the check's implicit transaction so Alembic owns the next one
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
