"""One-time login handoff and sessions shared with the ops (ASP.NET) app.

The ops page inserts a random token into gica_ai_sso; the chat page redeems it
exactly once through /api/sso and receives a session token for later calls.
Identity never travels in a readable form.
"""
from __future__ import annotations

import secrets

from sqlalchemy import Connection, Engine, create_engine, text

from config import settings

SSO_TABLE = "gica_ai_sso"
SESSION_TABLE = "gica_ai_session"
SESSION_HOURS = 8

_ENGINE: Engine | None = None


def _get_engine() -> Engine:
    global _ENGINE
    if _ENGINE is None:
        if not settings.database_url:
            raise RuntimeError("未配置 DATABASE_URL，无法完成登录校验")
        _ENGINE = create_engine(settings.database_url, pool_pre_ping=True)
    return _ENGINE


def _cleanup_expired(connection: Connection) -> None:
    """Drop rows that can no longer be used; runs once per login exchange."""
    connection.execute(text(f"DELETE FROM {SSO_TABLE} WHERE expire_date < DATEADD(hour, -1, GETDATE())"))
    connection.execute(text(f"DELETE FROM {SESSION_TABLE} WHERE expire_date < GETDATE()"))


def consume_login_token(token: str) -> dict[str, str] | None:
    """Redeem a one-time token and issue a session; None means invalid/used/expired."""
    with _get_engine().begin() as connection:
        _cleanup_expired(connection)
        row = connection.execute(
            text(
                f"""
                UPDATE {SSO_TABLE}
                SET used_date = GETDATE()
                OUTPUT inserted.company_code, inserted.user_code, inserted.domain
                WHERE token = :token AND used_date IS NULL AND expire_date > GETDATE()
                """
            ),
            {"token": token},
        ).mappings().first()
        if row is None:
            return None
        session = secrets.token_hex(24)
        connection.execute(
            text(
                f"""
                INSERT INTO {SESSION_TABLE} (token, company_code, user_code, domain, expire_date)
                VALUES (:token, :company_code, :user_code, :domain, DATEADD(hour, {SESSION_HOURS}, GETDATE()))
                """
            ),
            {
                "token": session,
                "company_code": row["company_code"],
                "user_code": row["user_code"],
                "domain": row["domain"],
            },
        )
    return {
        "session": session,
        "company_code": row["company_code"],
        "user": row["user_code"],
        "domain": row["domain"] or "",
    }


def get_session(session: str) -> dict[str, str] | None:
    """Return the identity bound to a session token, or None when missing/expired."""
    with _get_engine().connect() as connection:
        row = connection.execute(
            text(
                f"SELECT TOP 1 company_code, user_code, domain FROM {SESSION_TABLE} "
                "WHERE token = :token AND expire_date > GETDATE()"
            ),
            {"token": session},
        ).mappings().first()
    if row is None:
        return None
    return {"company_code": row["company_code"], "user": row["user_code"], "domain": row["domain"] or ""}
