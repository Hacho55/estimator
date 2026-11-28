"""Tablas ORM. Los repositorios no las exponen: devuelven dataclasses."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"

    job_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_name: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")
    documents_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    quarantined_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    discarded_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    error_code: Mapped[str | None] = mapped_column(String, nullable=True)
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


PSEUDONYM_UNIQUE = "uq_pseudonym_entity_pseudonym"


class PseudonymMapping(Base):
    __tablename__ = "pseudonym_mappings"
    __table_args__ = (
        UniqueConstraint("entity_type", "value_hmac", name="uq_pseudonym_entity_hmac"),
        UniqueConstraint("entity_type", "pseudonym", name=PSEUDONYM_UNIQUE),
        Index("ix_pseudonym_mappings_pseudonym", "pseudonym"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity_type: Mapped[str] = mapped_column(String, nullable=False)
    value_hmac: Mapped[str] = mapped_column(String(64), nullable=False)
    pseudonym: Mapped[str] = mapped_column(String, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")


class ForgetAuditLog(Base):
    __tablename__ = "forget_audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    subject_hmac: Mapped[str] = mapped_column(String(64), nullable=False)
    mappings_deleted: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    documents_affected: Mapped[Any] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    operator: Mapped[str] = mapped_column(String, nullable=False)
