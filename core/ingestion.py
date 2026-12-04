from __future__ import annotations

from pathlib import Path

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader

from core.vector_store import add_documents

SUPPORTED_SUFFIXES = {".txt", ".md", ".pdf"}


def load_file(path: Path) -> list[Document]:
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ValueError(f"不支持的文件类型: {suffix}；目前支持 {', '.join(sorted(SUPPORTED_SUFFIXES))}")
    if suffix == ".pdf":
        reader = PdfReader(str(path))
        return [Document(page_content=page.extract_text() or "", metadata={"source": path.name, "page": index + 1}) for index, page in enumerate(reader.pages) if page.extract_text()]
    return [Document(page_content=path.read_text(encoding="utf-8"), metadata={"source": path.name})]


def ingest_files(paths: list[Path], company_code: str) -> tuple[int, int, list[str]]:
    """Load, split and index files into the current company's knowledge scope.

    Every chunk is tagged with ``company_code`` so retrieval can enforce tenant
    isolation. Documents indexed without that tag are never returned.
    """
    docs = [document for path in paths for document in load_file(path)]
    for document in docs:
        document.metadata.update({"company_code": company_code, "kind": "knowledge"})
    chunks = RecursiveCharacterTextSplitter(chunk_size=700, chunk_overlap=120).split_documents(docs)
    if chunks:
        add_documents(chunks)
    return len(docs), len(chunks), [path.name for path in paths]
