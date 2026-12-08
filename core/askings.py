from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, create_engine, text

from config import settings

TABLE = "gica_ai_askings"

_ENGINE: Engine | None = None


def _get_engine() -> Engine:
    global _ENGINE
    if _ENGINE is None:
        if not settings.database_url:
            raise RuntimeError("未配置 DATABASE_URL，无法保存提问历史")
        _ENGINE = create_engine(settings.database_url, pool_pre_ping=True)
    return _ENGINE


def save_asking(question: str, sql_statement: str, create_user: str) -> None:
    """Store one question per user.

    A repeated question is not inserted again: its create_date and
    sql_statement are refreshed so the record moves to the top of history.
    """
    question = question.strip()[:500]
    create_user = (create_user or "").strip()[:40]
    if not question or not create_user:
        return
    sql_statement = (sql_statement or "").strip()[:4000]
    params = {"question": question, "sql_statement": sql_statement, "create_user": create_user}
    with _get_engine().begin() as connection:
        exists = connection.execute(
            text(f"SELECT TOP 1 id FROM {TABLE} WHERE create_user = :create_user AND question = :question"),
            params,
        ).first()
        if exists:
            connection.execute(
                text(f"UPDATE {TABLE} SET sql_statement = :sql_statement, create_date = GETDATE() WHERE id = :id"),
                {**params, "id": exists[0]},
            )
            return
        connection.execute(
            text(f"INSERT INTO {TABLE} (question, sql_statement, create_user, create_date) VALUES (:question, :sql_statement, :create_user, GETDATE())"),
            params,
        )


def list_askings(create_user: str, limit: int = 100) -> list[dict[str, Any]]:
    """Return the caller's questions, newest first."""
    limit = max(1, min(limit, 200))
    sql = f"SELECT TOP {limit} id, question, create_date FROM {TABLE} WHERE create_user = :create_user ORDER BY create_date DESC, id DESC"
    with _get_engine().connect() as connection:
        rows = connection.execute(text(sql), {"create_user": create_user}).mappings()
        return [dict(row) for row in rows]
