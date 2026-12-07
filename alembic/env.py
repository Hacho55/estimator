"""Entorno de Alembic: la URL sale de la configuración de la app, no de alembic.ini."""

from __future__ import annotations

from logging.config import fileConfig

import pgvector.sqlalchemy
from sqlalchemy import create_engine

from alembic import context
from app.config import DatabaseSettings, sync_database_url
from app.persistence.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
URL = sync_database_url(DatabaseSettings().DATABASE_URL)


def run_migrations_offline() -> None:
    context.configure(url=URL, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(URL)
    with engine.connect() as connection:
        connection.dialect.ischema_names["vector"] = pgvector.sqlalchemy.Vector
        # Una transacción por migración: la 0005 crea su índice con CONCURRENTLY en un bloque autocommit, que confirma lo
        # anterior (lo recomienda ``MigrationContext.autocommit_block``).
        context.configure(connection=connection, target_metadata=target_metadata, transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
