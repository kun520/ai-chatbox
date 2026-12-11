"""One-time login handoff and sessions shared with the ops (ASP.NET) app.

The ops page inserts a random token into gica_ai_sso of its own database; the
chat page redeems it exactly once through /api/sso and receives a session token
for later calls. Identity never travels in a readable form.

Tokens live in each site's business database (gica_ai_sso), so redemption looks
them up in every configured database. Sessions live in the default database.
"""
from __future__ import annotations

import secrets

from sqlalchemy import Connection, text

from core.db import candidate_database_urls, engine_by_url, engine_for

SSO_TABLE = "gica_ai_sso"
SESSION_TABLE = "gica_ai_session"
SESSION_HOURS = 8


def _cleanup_sessions(connection: Connection) -> None:
    connection.execute(text(f"DELETE FROM {SESSION_TABLE} WHERE expire_date < GETDATE()"))


def _cleanup_tokens(connection: Connection) -> None:
    """Drop expired tokens; redemption already rejects them, so they are dead rows."""
    connection.execute(text(f"DELETE FROM {SSO_TABLE} WHERE expire_date < GETDATE()"))


def _redeem(url: str, token: str) -> dict[str, str] | None:
    """Try to consume the token in one business database."""
    try:
        with engine_by_url(url).begin() as connection:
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
            if row is not None:
                # Only the site that owns this token needs its history pruned.
                _cleanup_tokens(connection)
    except Exception:
        # Missing table or unreachable database: this site simply does not match.
        return None
    if row is None:
        return None
    return {"company_code": row["company_code"], "user": row["user_code"], "domain": row["domain"] or ""}


def consume_login_token(token: str) -> dict[str, str] | None:
    """Redeem a one-time token and issue a session; None means invalid/used/expired."""
    identity = None
    for url in candidate_database_urls():
        identity = _redeem(url, token)
        if identity is not None:
            break
    if identity is None:
        return None
    session = secrets.token_hex(24)
    with engine_for(None).begin() as connection:
        _cleanup_sessions(connection)
        connection.execute(
            text(
                f"""
                INSERT INTO {SESSION_TABLE} (token, company_code, user_code, domain, expire_date)
                VALUES (:token, :company_code, :user_code, :domain, DATEADD(hour, {SESSION_HOURS}, GETDATE()))
                """
            ),
            {
                "token": session,
                "company_code": identity["company_code"],
                "user_code": identity["user"],
                "domain": identity["domain"],
            },
        )
    return {"session": session, **identity}


def get_session(session: str) -> dict[str, str] | None:
    """Return the identity bound to a session token, or None when missing/expired."""
    with engine_for(None).connect() as connection:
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
