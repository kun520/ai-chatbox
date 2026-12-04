from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from config import settings
from core.graph import ask
from core.ingestion import SUPPORTED_SUFFIXES, ingest_files
from core.schemas import COMPANY_CODE_ERROR, ChatRequest, ChatResponse, IngestResponse, is_valid_company_code
from core.sql_agent import query_database

app = FastAPI(title="LangGraph RAG Assistant", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"])


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "vector_database": "Qdrant (local)"}


@app.post("/api/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    """Single customer entry: text in, answer/table/sources out."""
    answer, calls, sources, table = ask(request.message, request.thread_id, request.company_code)
    return ChatResponse(answer=answer, table=table, tool_calls=calls, sources=sources)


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
def query_tsql(request: ChatRequest) -> dict:
    """Natural language → LangGraph function call → read-only T-SQL → table rows."""
    result = query_database(request.message, request.company_code)
    if "error" in result:
        # Keep error bodies JSON so the browser can always show a useful error.
        raise HTTPException(status_code=502, detail=result)
    return result


app.mount("/", StaticFiles(directory=str(settings.project_root / "frontend"), html=True), name="frontend")
