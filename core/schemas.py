from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

# Company codes come from the upstream login system; they are never defaulted.
COMPANY_CODE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
COMPANY_CODE_ERROR = "缺少或非法的公司编码 company_code：仅允许字母、数字、下划线、连字符，长度 1-32"
# Login user, required exactly like the company code.
USER_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
USER_ERROR = "缺少或非法的登录用户 user：仅允许字母、数字、下划线、连字符，长度 1-40"


def is_valid_company_code(value: str) -> bool:
    return bool(COMPANY_CODE_PATTERN.fullmatch(value or ""))


def is_valid_user(value: str) -> bool:
    return bool(USER_PATTERN.fullmatch(value or ""))


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    thread_id: str = Field(default="default", min_length=1, max_length=128)
    company_code: str = Field(min_length=1, max_length=32)
    user: str = Field(min_length=1, max_length=40)

    @field_validator("company_code")
    @classmethod
    def validate_company_code(cls, value: str) -> str:
        if not is_valid_company_code(value):
            raise ValueError(COMPANY_CODE_ERROR)
        return value

    @field_validator("user")
    @classmethod
    def validate_user(cls, value: str) -> str:
        if not is_valid_user(value):
            raise ValueError(USER_ERROR)
        return value


class Source(BaseModel):
    content: str
    source: str
    page: int | None = None


class TableResult(BaseModel):
    columns: list[str]
    rows: list[dict[str, Any]]
    truncated: bool = False


class ChatResponse(BaseModel):
    answer: str
    table: TableResult | None = None
    sources: list[Source] = []
    tool_calls: list[dict[str, Any]] = []


class IngestResponse(BaseModel):
    documents: int
    chunks: int
    sources: list[str]


class AskingSummary(BaseModel):
    id: int
    question: str
    create_date: datetime | None = None


class AskingSummaryList(BaseModel):
    items: list[AskingSummary] = []
