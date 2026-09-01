from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    thread_id: str = Field(default="default", min_length=1, max_length=128)
    company_code: str = Field(min_length=1, max_length=32)


class Source(BaseModel):
    content: str
    source: str
    page: int | None = None


class ChatResponse(BaseModel):
    answer: str
    sources: list[Source] = []
    tool_calls: list[dict[str, Any]] = []


class IngestResponse(BaseModel):
    documents: int
    chunks: int
    sources: list[str]
