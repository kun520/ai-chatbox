from __future__ import annotations

import tempfile
import time
import warnings
from pathlib import Path

# langgraph creates langchain_core's Reviver at import time, which warns about a
# future default change we cannot influence. Heavy imports (torch et al.) reset
# the warnings filters, so hook showwarning instead of filterwarnings.
_showwarning = warnings.showwarning


def _quiet_showwarning(message, category, filename, lineno, file=None, line=None):
    if "allowed_objects" in str(message):
        return
    _showwarning(message, category, filename, lineno, file, line)


warnings.showwarning = _quiet_showwarning

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from config import settings
from core.askings import list_askings, save_asking
from core.graph import ask
from core.ingestion import SUPPORTED_SUFFIXES, ingest_files
from core.matching import enrich_fields, reload_matcher
from core.ocr import recognize
from core.schemas import (
    COMPANY_CODE_ERROR,
    AskingSummaryList,
    ChatRequest,
    ChatResponse,
    IngestResponse,
    SsoRequest,
    SsoResponse,
    is_valid_company_code,
)
from core.sql_agent import query_database
from core.sso import consume_login_token, get_session


app = FastAPI(title="LangGraph RAG Assistant", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def disable_frontend_cache(request: Request, call_next):
    """Always revalidate the page and its assets so JS fixes reach browsers."""
    response = await call_next(request)
    path = request.url.path
    if path.endswith(".html") or path.startswith(("/js/", "/css/")):
        response.headers["Cache-Control"] = "no-store, must-revalidate"
    return response


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "vector_database": "Qdrant (local)"}


def _resolve_login(request: Request) -> dict[str, str]:
    """Identity comes only from a valid session header."""
    session = request.headers.get("x-session", "").strip()
    if not session:
        raise HTTPException(status_code=401, detail="缺少登录会话，请从业务系统打开本页面")
    identity = get_session(session)
    if identity is None:
        raise HTTPException(status_code=401, detail="登录已过期，请从业务系统重新打开本页面")
    return identity


@app.post("/api/sso", response_model=SsoResponse)
def sso_login(payload: SsoRequest) -> SsoResponse:
    """Redeem the one-time token created by the ops page and start a session."""
    identity = consume_login_token(payload.token)
    if identity is None:
        raise HTTPException(status_code=401, detail="登录链接无效或已过期，请从业务系统重新打开")
    return SsoResponse(**identity)


@app.post("/api/chat", response_model=ChatResponse)
def chat(payload: ChatRequest, request: Request) -> ChatResponse:
    """Single customer entry: text in, answer/table/sources out."""
    identity = _resolve_login(request)
    company_code, user, domain = identity["company_code"], identity["user"], identity["domain"]
    answer, calls, sources, table, sql = ask(payload.message, payload.thread_id, company_code, domain)
    if sql:
        # History is auxiliary; a logging failure must never break the answer.
        try:
            save_asking(payload.message, sql, user, domain)
        except Exception:
            pass
    return ChatResponse(answer=answer, table=table, tool_calls=calls, sources=sources)


@app.get("/api/askings", response_model=AskingSummaryList)
def asking_history(request: Request) -> AskingSummaryList:
    """The caller's past questions in the current site, newest first."""
    identity = _resolve_login(request)
    return AskingSummaryList(items=list_askings(identity["user"], identity["domain"]))


@app.post("/api/knowledge/ingest", response_model=IngestResponse)
def ingest_knowledge(files: list[UploadFile] = File(...), company_code: str = Form(min_length=1, max_length=32)) -> IngestResponse:
    """Upload .txt/.md/.pdf files into the caller company's knowledge scope.

    Same trust model as the other endpoints: company_code comes from the
    upstream login system and is not re-authenticated here.
    """
    if not files:
        raise HTTPException(status_code=400, detail="请至少上传一个文件")
    if not is_valid_company_code(company_code):
        raise HTTPException(status_code=400, detail=COMPANY_CODE_ERROR)
    with tempfile.TemporaryDirectory() as directory:
        paths: list[Path] = []
        for upload in files:
            name = Path(upload.filename or "").name
            if Path(name).suffix.lower() not in SUPPORTED_SUFFIXES:
                raise HTTPException(status_code=400, detail=f"不支持的文件类型: {name or '(未命名文件)'}；目前支持 {', '.join(sorted(SUPPORTED_SUFFIXES))}")
            target = Path(directory) / name
            target.write_bytes(upload.file.read())
            paths.append(target)
        try:
            documents, chunks, sources = ingest_files(paths, company_code)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"知识库入库失败: {exc}") from exc
    return IngestResponse(documents=documents, chunks=chunks, sources=sources)


@app.post("/api/query")
def query_tsql(payload: ChatRequest, request: Request) -> dict:
    """Natural language → LangGraph function call → read-only T-SQL → table rows."""
    identity = _resolve_login(request)
    result = query_database(payload.message, identity["company_code"], identity["domain"])
    if "error" in result:
        # Keep error bodies JSON so the browser can always show a useful error.
        raise HTTPException(status_code=502, detail=result)
    return result


@app.post("/api/ocr/recognize")
def ocr_recognize(
    request: Request,
    doc_type: str = Form("DEFAULT"),
    text: str = Form(""),
    file: UploadFile | None = File(None),
) -> dict:
    """单据识别：图片/PDF/文本 → 结构化字段，并按业务库补齐公司、城市编码。"""
    identity = _resolve_login(request)
    if not text.strip() and file is None:
        raise HTTPException(status_code=400, detail="请提供文本或文件")

    content = file.file.read() if file is not None else b""
    ocr_start = time.perf_counter()
    try:
        result = recognize(text, content, file.filename if file is not None else "", doc_type)
    except Exception as exc:
        raise HTTPException(status_code=502, detail={"error": str(exc)}) from exc
    result["ocr_time"] = round(time.perf_counter() - ocr_start, 3)
    if doc_type != "DEFAULT":
        result["doc_type"] = doc_type

    match_start = time.perf_counter()
    result["data"] = enrich_fields(result.get("data") or {}, identity["domain"])
    result["match_time"] = round(time.perf_counter() - match_start, 3)
    return result


@app.post("/api/match/reload")
def reload_matching(request: Request) -> dict:
    """公司/城市对照数据有更新时重建当前站点的匹配缓存。"""
    identity = _resolve_login(request)
    try:
        counts = reload_matcher(identity["domain"])
    except Exception as exc:
        raise HTTPException(status_code=502, detail={"error": f"刷新匹配数据失败: {exc}"}) from exc
    return {"status": "success", "message": f"已刷新公司 {counts['companies']} 条、城市 {counts['cities']} 条"}


app.mount("/", StaticFiles(directory=str(settings.project_root / "frontend"), html=True), name="frontend")
