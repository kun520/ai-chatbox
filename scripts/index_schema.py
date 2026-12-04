"""Index the bundled database schema into Qdrant for SQL-generation RAG."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from langchain_core.documents import Document

from config import settings
from core.vector_store import add_documents


def main() -> None:
    schema = settings.project_root / "data" / "database_schema.md"
    add_documents(
        [Document(page_content=schema.read_text(encoding="utf-8"), metadata={"source": schema.name, "kind": "database_schema"})],
        collection=settings.qdrant_schema_collection,
    )
    print(f"Indexed {schema.name} into Qdrant collection '{settings.qdrant_schema_collection}'.")


if __name__ == "__main__":
    main()
