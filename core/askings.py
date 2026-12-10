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


def save_asking(question: str, sql_statement: str, user_code: str) -> None:
    """Store one question per user.

    A repeated question is not inserted again: its create_date and
    sql_statement are refreshed so the record moves to the top of history.
    """
    question = question.strip()[:500]
    user_code = (user_code or "").strip()[:40]
    if not question or not user_code:
        return
    sql_statement = (sql_statement or "").strip()[:4000]
    params = {"question": question, "sql_statement": sql_statement, "user_code": user_code}
    with _get_engine().begin() as connection:
        exists = connection.execute(
            text(f"SELECT TOP 1 id FROM {TABLE} WHERE user_code = :user_code AND question = :question"),
            params,
        ).first()
        if exists:
            connection.execute(
                text(f"UPDATE {TABLE} SET sql_statement = :sql_statement, create_date = GETDATE() WHERE id = :id"),
                {**params, "id": exists[0]},
            )
            return
        connection.execute(
            text(f"INSERT INTO {TABLE} (question, sql_statement, user_code, create_date) VALUES (:question, :sql_statement, :user_code, GETDATE())"),
            params,
        )


def list_askings(user_code: str, limit: int = 100) -> list[dict[str, Any]]:
    """Return the caller's questions, newest first."""
    limit = max(1, min(limit, 200))
    sql = f"SELECT TOP {limit} id, question, create_date FROM {TABLE} WHERE user_code = :user_code ORDER BY create_date DESC, id DESC"
    with _get_engine().connect() as connection:
        rows = connection.execute(text(sql), {"user_code": user_code}).mappings()
        return [dict(row) for row in rows]
