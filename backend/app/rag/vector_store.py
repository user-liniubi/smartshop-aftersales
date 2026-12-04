from dataclasses import dataclass
from pathlib import Path
from typing import Any

import chromadb

COLLECTION_NAME = "knowledge_chunks"


@dataclass(frozen=True)
class VectorChunk:
    vector_id: str
    content: str
    document_id: int
    chunk_index: int
    filename: str
    title: str
    product_id: int | None
    category: str
    page: int | None
    heading: str | None


@dataclass(frozen=True)
class RetrievedChunk:
    vector_id: str
    content: str
    document_id: int
    chunk_index: int
    filename: str
    title: str
    page: int | None
    heading: str | None
    similarity: float
    product_id: int | None = None
    category: str = "business_policy"
    vector_similarity: float | None = None
    lexical_score: float = 0.0
    fusion_score: float = 0.0
    rerank_score: float | None = None


class ChromaVectorStore:
    """Persistent Chroma collection for knowledge chunks."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(path=str(self.path))
        self._collection = self._client.get_or_create_collection(
            name=COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )

    def upsert(
        self,
        chunks: list[VectorChunk],
        embeddings: list[list[float]],
    ) -> None:
        if len(chunks) != len(embeddings):
            raise ValueError("chunks and embeddings must have the same length")
        if not chunks:
            return

        self._collection.upsert(
            ids=[chunk.vector_id for chunk in chunks],
            embeddings=embeddings,
            documents=[chunk.content for chunk in chunks],
            metadatas=[
                {
                    "document_id": chunk.document_id,
                    "chunk_index": chunk.chunk_index,
                    "filename": chunk.filename,
                    "title": chunk.title,
                    "product_id": chunk.product_id or 0,
                    "category": chunk.category,
                    "page": chunk.page or 0,
                    "heading": chunk.heading or "",
                }
                for chunk in chunks
            ],
        )

    def query(
        self,
        embedding: list[float],
        *,
        top_k: int,
        product_id: int | None = None,
        categories: tuple[str, ...] | None = None,
    ) -> list[RetrievedChunk]:
        conditions: list[dict[str, Any]] = []
        if product_id is not None:
            conditions.append({"product_id": {"$in": [product_id, 0]}})
        if categories:
            conditions.append({"category": {"$in": list(categories)}})
        where: dict[str, Any] | None = None
        if len(conditions) == 1:
            where = conditions[0]
        elif conditions:
            where = {"$and": conditions}

        result = self._collection.query(
            query_embeddings=[embedding],
            n_results=top_k,
            where=where,
            include=["documents", "metadatas", "distances"],
        )
        documents = result.get("documents", [[]])[0]
        metadatas = result.get("metadatas", [[]])[0]
        distances = result.get("distances", [[]])[0]
        ids = result.get("ids", [[]])[0]

        retrieved: list[RetrievedChunk] = []
        for vector_id, content, metadata, distance in zip(
            ids,
            documents,
            metadatas,
            distances,
            strict=True,
        ):
            retrieved.append(
                RetrievedChunk(
                    vector_id=vector_id,
                    content=content or "",
                    document_id=int(metadata["document_id"]),
                    chunk_index=int(metadata["chunk_index"]),
                    filename=str(metadata["filename"]),
                    title=str(metadata["title"]),
                    category=str(metadata.get("category", "business_policy")),
                    page=int(metadata["page"]) or None,
                    heading=str(metadata["heading"]) or None,
                    product_id=int(metadata.get("product_id", 0)) or None,
                    similarity=1.0 - float(distance),
                    vector_similarity=1.0 - float(distance),
                )
            )
        return retrieved

    def all_chunks(self) -> list[RetrievedChunk]:
        """Load source documents for the in-process BM25 index."""

        result = self._collection.get(include=["documents", "metadatas"])
        documents = result.get("documents") or []
        metadatas = result.get("metadatas") or []
        ids = result.get("ids") or []
        chunks: list[RetrievedChunk] = []
        for vector_id, content, metadata in zip(ids, documents, metadatas, strict=True):
            chunks.append(
                RetrievedChunk(
                    vector_id=vector_id,
                    content=content or "",
                    document_id=int(metadata["document_id"]),
                    chunk_index=int(metadata["chunk_index"]),
                    filename=str(metadata["filename"]),
                    title=str(metadata["title"]),
                    category=str(metadata.get("category", "business_policy")),
                    page=int(metadata["page"]) or None,
                    heading=str(metadata["heading"]) or None,
                    product_id=int(metadata.get("product_id", 0)) or None,
                    similarity=0.0,
                )
            )
        return chunks

    def delete(self, vector_ids: list[str]) -> None:
        if vector_ids:
            self._collection.delete(ids=vector_ids)
