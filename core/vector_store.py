from __future__ import annotations

from functools import lru_cache
from uuid import uuid4

# Config must load before embeddings so HF_ENDPOINT is applied to huggingface_hub.
from config import settings
from langchain_community.embeddings import HuggingFaceEmbeddings
from langchain_core.documents import Document
from langchain_qdrant import QdrantVectorStore
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, FieldCondition, Filter, MatchValue, VectorParams

# Documents are stored as {"page_content": ..., "metadata": {...}}, so payload
# filters address metadata fields through the "metadata." prefix.
COMPANY_PAYLOAD_KEY = "metadata.company_code"


@lru_cache
def embeddings() -> HuggingFaceEmbeddings:
    return HuggingFaceEmbeddings(model_name=settings.embedding_model, model_kwargs={"device": "cpu"}, encode_kwargs={"normalize_embeddings": True})


@lru_cache
def qdrant_client() -> QdrantClient:
    """One local client per process: Qdrant's file mode locks the storage folder."""
    settings.qdrant_path.mkdir(parents=True, exist_ok=True)
    return QdrantClient(path=str(settings.qdrant_path))


@lru_cache
def vector_store(collection: str | None = None) -> QdrantVectorStore:
    name = collection or settings.qdrant_collection
    client = qdrant_client()
    if name not in {item.name for item in client.get_collections().collections}:
        dimension = len(embeddings().embed_query("初始化向量库"))
        client.create_collection(collection_name=name, vectors_config=VectorParams(size=dimension, distance=Distance.COSINE))
    return QdrantVectorStore(client=client, collection_name=name, embedding=embeddings())


def add_documents(documents: list[Document], collection: str | None = None) -> list[str]:
    ids = [str(uuid4()) for _ in documents]
    vector_store(collection).add_documents(documents, ids=ids)
    return ids


def similarity_search(query: str, k: int = 4, collection: str | None = None, company_code: str | None = None) -> list[Document]:
    """Search a collection, optionally restricted to one company's documents.

    A company filter is a hard tenant boundary: documents that were indexed
    without a matching ``metadata.company_code`` are never returned.
    """
    query_filter = None
    if company_code is not None:
        query_filter = Filter(must=[FieldCondition(key=COMPANY_PAYLOAD_KEY, match=MatchValue(value=company_code))])
    return vector_store(collection).similarity_search(query, k=k, filter=query_filter)
