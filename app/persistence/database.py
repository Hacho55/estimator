"""Motores SQLAlchemy (síncrono y asíncrono), perezosos: importar este módulo no abre ninguna conexión."""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import async_database_url, get_settings, sync_database_url


@lru_cache
def get_engine() -> Engine:
    return create_engine(sync_database_url(get_settings().DATABASE_URL), pool_pre_ping=True, hide_parameters=True)


@lru_cache
def get_async_engine() -> AsyncEngine:
    return create_async_engine(async_database_url(get_settings().DATABASE_URL), pool_pre_ping=True, hide_parameters=True)


@lru_cache
def get_async_session_factory() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=get_async_engine(), expire_on_commit=False)


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def get_session() -> Iterator[Session]:
    """Dependencia de FastAPI: una sesión por petición."""
    with get_session_factory()() as session:
        yield session
