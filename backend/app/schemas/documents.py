from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    filename: str
    title: str
    document_type: str
    status: str
    source: str
    created_at: datetime
    ingested_at: datetime | None


class IngestResult(BaseModel):
    seed_documents_registered: int
    documents_ingested: int
    chunks_created: int
    embedding_model: str | None


class SearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    limit: int = Field(4, ge=1, le=10)


class SearchHit(BaseModel):
    chunk_id: int
    document_id: int
    filename: str
    title: str
    heading: str
    score: float
    content: str


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)


class Source(BaseModel):
    document_id: int
    filename: str
    title: str
    heading: str
    score: float


class AskResponse(BaseModel):
    answer: str
    sources: list[Source]
    llm_used: bool
    note: str | None
