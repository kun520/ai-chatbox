from __future__ import annotations

from functools import lru_cache
from uuid import uuid4

from langchain_community.embeddings import HuggingFaceEmbeddings
from langchain_core.documents import Document
from langchain_qdrant import QdrantVectorStore
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams

from config import settings


@lru_cache
def embeddings() -> HuggingFaceEmbeddings:
    return HuggingFaceEmbeddings(model_name=settings.embedding_model, model_kwargs={"device": "cpu"}, encode_kwargs={"normalize_embeddings": True})


@lru_cache
def vector_store() -> QdrantVectorStore:
    settings.qdrant_path.mkdir(parents=True, exist_ok=True)
    client = QdrantClient(path=str(settings.qdrant_path))
    collection = settings.qdrant_collection
    if collection not in {item.name for item in client.get_collections().collections}:
        dimension = len(embeddings().embed_query("初始化向量库"))
        client.create_collection(collection_name=collection, vectors_config=VectorParams(size=dimension, distance=Distance.COSINE))
    return QdrantVectorStore(client=client, collection_name=collection, embedding=embeddings())


def add_documents(documents: list[Document]) -> list[str]:
    ids = [str(uuid4()) for _ in documents]
    vector_store().add_documents(documents, ids=ids)
    return ids


def similarity_search(query: str, k: int = 4) -> list[Document]:
    return vector_store().similarity_search(query, k=k)
