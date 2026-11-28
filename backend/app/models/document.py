from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Document(Base):
    """A synthetic hospital policy document (never real or confidential material)."""

    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("filename", name="uq_documents_filename"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(120))
    title: Mapped[str] = mapped_column(String(200))
    document_type: Mapped[str] = mapped_column(String(60), default="policy")
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="PENDING")   # PENDING | INGESTED
    source: Mapped[str] = mapped_column(String(20), default="upload")    # seed | upload
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ingested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DocumentChunk(Base):
    """A retrievable passage. The embedding is stored as a JSON list of floats so the same code
    runs on PostgreSQL and SQLite; similarity is computed in the application (see rag_service)."""

    __tablename__ = "document_chunks"
    __table_args__ = (Index("ix_chunks_document_id", "document_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    chunk_index: Mapped[int] = mapped_column()
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(JSON)
    embedding_model: Mapped[str] = mapped_column(String(60))
    meta: Mapped[dict | None] = mapped_column(JSON)
