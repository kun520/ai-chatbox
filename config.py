"""Single configuration source for the LangGraph T-SQL application."""
from __future__ import annotations

from pathlib import Path
from typing import Annotated

from pydantic import BeforeValidator, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _split_csv(value: str | list[str]) -> list[str]:
    if isinstance(value, list):
        return value
    return [part.strip() for part in value.split(",") if part.strip()]


class Settings(BaseSettings):
    """Load secrets and deployment settings from the root .env file."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", enable_decoding=False)

    project_root: Path = Path(__file__).resolve().parent
    openai_api_key: str
    openai_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    chat_model: str = "qwen-plus"
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    qdrant_path: Path = Path("data/qdrant")
    qdrant_collection: str = "knowledge_base"
    enable_schema_rag: bool = False
    database_url: str | None = None
    sql_query_limit: int = 100
    cors_origins: Annotated[list[str], BeforeValidator(_split_csv)] = ["http://localhost:5088"]

    @field_validator("qdrant_path", mode="before")
    @classmethod
    def resolve_qdrant_path(cls, value: str | Path) -> Path:
        return Path(value).resolve()


settings = Settings()
