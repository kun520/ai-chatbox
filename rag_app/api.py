from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from config import settings
from rag_app.graph import ask
from rag_app.schemas import ChatRequest, ChatResponse
from rag_app.sql_agent import query_database

app = FastAPI(title="LangGraph RAG Assistant", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"])


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "vector_database": "Qdrant (local)"}


@app.post("/api/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    answer, calls, sources = ask(request.message, request.thread_id)
    return ChatResponse(answer=answer, tool_calls=calls, sources=sources)


@app.post("/api/query")
def query_tsql(request: ChatRequest) -> dict:
    """Natural language → LangGraph function call → read-only T-SQL → table rows."""
    result = query_database(request.message, request.company_code)
    if "error" in result:
        # Keep error bodies JSON so the browser can always show a useful error.
        raise HTTPException(status_code=502, detail=result)
    return result


app.mount("/", StaticFiles(directory=str(settings.project_root / "frontend"), html=True), name="frontend")
