"""Per-site database routing.

One chat deployment can serve several ops sites (for example
http://host and http://host/gica), each with its own business database. The
site root carried in gica_ai_sso.domain selects the business database: paths
starting with /gica use DATABASE_URL_GICA, every other site keeps using
DATABASE_URL. Hosts are never hardcoded, so IPs and domain names behave the
same way.

Login tokens, sessions and question history live in one shared database
(AI_DATABASE_URL, falling back to DATABASE_URL) instead of per-site databases.
"""
from __future__ import annotations

import threading
from urllib.parse import urlparse

from sqlalchemy import Engine, create_engine

from config import settings

_ENGINES: dict[str, Engine] = {}
_LOCK = threading.Lock()
GICA_PREFIX = "/gica"


def normalize_domain(domain: str | None) -> str:
    value = (domain or "").strip().lower().rstrip("/")
    if not value:
        return ""
    if "://" not in value:
        value = "http://" + value
    return value


def is_gica_domain(domain: str | None) -> bool:
    path = urlparse(normalize_domain(domain)).path or ""
    return path == GICA_PREFIX or path.startswith(GICA_PREFIX + "/")


def database_url_for(domain: str | None) -> str | None:
    if is_gica_domain(domain) and settings.database_url_gica:
        return settings.database_url_gica
    return settings.database_url


def ai_database_url() -> str | None:
    """Shared database for login tokens, sessions and question history."""
    return settings.ai_database_url or settings.database_url


def engine_by_url(url: str) -> Engine:
    engine = _ENGINES.get(url)
    if engine is None:
        with _LOCK:
            engine = _ENGINES.get(url)
            if engine is None:
                engine = create_engine(url, pool_pre_ping=True)
                _ENGINES[url] = engine
    return engine


def engine_for(domain: str | None) -> Engine:
    """Business database for the site identified by domain."""
    url = database_url_for(domain)
    if not url:
        raise RuntimeError("未配置 DATABASE_URL，无法连接业务数据库")
    return engine_by_url(url)


def engine_ai() -> Engine:
    """Shared database used by the auth and history tables."""
    url = ai_database_url()
    if not url:
        raise RuntimeError("未配置 DATABASE_URL，无法连接登录数据库")
    return engine_by_url(url)


def candidate_database_urls() -> list[str]:
    """Business databases that may hold a login token (default + /gica)."""
    urls: list[str] = []
    for url in (settings.database_url, settings.database_url_gica):
        if url and url not in urls:
            urls.append(url)
    return urls
