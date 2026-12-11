"""Single configuration source for the LangGraph T-SQL application."""
from __future__ import annotations

import os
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
    chat_model: str = "qwen3.7-plus"
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    # Mirror for huggingface.co when the default host is unreachable.
    hf_endpoint: str | None = None
    qdrant_path: Path = Path("data/qdrant")
    qdrant_collection: str = "knowledge_base"
    # Table-schema embeddings live in their own collection so knowledge-base
    # retrieval never returns schema fragments (and vice versa).
    qdrant_schema_collection: str = "database_schema"
    enable_schema_rag: bool = False
    database_url: str | None = None
    # Database for the /gica site. Domains whose path starts with /gica use it;
    # every other site keeps using database_url.
    database_url_gica: str | None = None
    # Shared database for gica_ai_sso / gica_ai_session / gica_ai_askings
    # (usually master or a dedicated database). Blank falls back to database_url.
    ai_database_url: str | None = None
    sql_query_limit: int = 100
    app_host: str = "127.0.0.1"
    app_port: int = 5088
    cors_origins: Annotated[list[str], BeforeValidator(_split_csv)] = ["http://localhost:5088"]

    @field_validator("qdrant_path", mode="before")
    @classmethod
    def resolve_qdrant_path(cls, value: str | Path) -> Path:
        return Path(value).resolve()


settings = Settings()

# huggingface_hub resolves HF_ENDPOINT once, at import time. Entrypoints import
# config before any embedding code, so setting it here takes effect.
if settings.hf_endpoint:
    os.environ.setdefault("HF_ENDPOINT", settings.hf_endpoint)
