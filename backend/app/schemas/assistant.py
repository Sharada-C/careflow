from typing import Any

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)


class ChatResponse(BaseModel):
    answer: str
    intents: list[str]
    tools_used: list[str]
    data: dict[str, Any]
    sources: list[dict[str, Any]]
    llm_used: bool
    note: str | None
