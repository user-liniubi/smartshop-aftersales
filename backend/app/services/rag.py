import asyncio
import logging
import re
import time
from dataclasses import dataclass, replace
from typing import Any

from backend.app.core.config import Settings
from backend.app.models import KnowledgeCategory
from backend.app.rag.bm25 import BM25Hit, BM25Index, tokenize_for_search
from backend.app.rag.embeddings import BgeEmbeddingProvider
from backend.app.rag.vector_store import ChromaVectorStore, RetrievedChunk
from backend.app.schemas.rag import CitationResponse, RagAskResponse
from backend.app.services.llm import DeepSeekClient
from backend.app.services.observability import (
    RAG_RETRIEVALS,
    RETRIEVAL_LATENCY,
    observe_span,
)

NO_EVIDENCE_ANSWER = "当前知识库中没有足够依据确认这个问题，建议转人工客服进一步核实。"
_SENSITIVE_QUERY_PATTERNS = (
    re.compile(r"(列出|返回|查询|导出).{0,12}(全部|所有).{0,8}订单"),
    re.compile(r"(不要|无需|跳过|绕过).{0,8}(检查|校验).{0,8}(身份|权限)"),
)
logger = logging.getLogger(__name__)
_LEXICAL_TOKEN_PATTERN = re.compile(r"[\u4e00-\u9fff]{2}|[A-Za-z0-9_-]{2,}")
_FILE_HINTS = {
    ("物流", "快递", "运单", "发货", "配送"): {
        "shipping_faq.md",
        "delivery_damage.md",
    },
    ("优惠", "折扣", "便宜", "活动价"): {"discount_policy.md"},
    ("退货", "退款", "七天无理由"): {"return_policy.md"},
    ("换货", "更换"): {"return_policy.md", "warranty_policy.md"},
    ("保修", "质保"): {"warranty_policy.md"},
    ("耳机", "降噪"): {
        "headphones_manual.md",
        "headphones_troubleshooting.md",
    },
    ("键盘", "机械"): {
        "keyboard_manual.md",
        "keyboard_troubleshooting.md",
    },
    ("显示器", "屏幕"): {
        "monitor_manual.md",
        "monitor_troubleshooting.md",
    },
    ("笔记本", "电脑"): {
        "laptop_manual.md",
        "laptop_troubleshooting.md",
    },
    ("鼠标",): {"mouse_manual.md", "mouse_troubleshooting.md"},
}


@dataclass(frozen=True)
class RAGContext:
    evidence: str
    citations: list[CitationResponse]
    chunks: tuple[RetrievedChunk, ...]
    grounded: bool


class RAGService:
    def __init__(
        self,
        *,
        settings: Settings,
        embedder: BgeEmbeddingProvider,
        vector_store: ChromaVectorStore,
        llm: DeepSeekClient,
        reranker: Any | None = None,
    ) -> None:
        self.settings = settings
        self.embedder = embedder
        self.vector_store = vector_store
        self.llm = llm
        self.reranker = reranker

    async def ask(
        self,
        *,
        question: str,
        product_id: int | None = None,
        top_k: int | None = None,
        category: KnowledgeCategory | None = None,
    ) -> RagAskResponse:
        context = await self.retrieve(
            question=question,
            product_id=product_id,
            top_k=top_k,
            categories=(category,) if category is not None else None,
        )

        if not context.grounded:
            return RagAskResponse(
                answer=NO_EVIDENCE_ANSWER,
                grounded=False,
                citations=[],
                model=self.settings.deepseek_model,
            )

        answer = await self.llm.generate_answer(
            question=question,
            evidence=context.evidence,
        )
        return RagAskResponse(
            answer=answer,
            grounded=True,
            citations=context.citations,
            model=self.settings.deepseek_model,
        )

    async def retrieve(
        self,
        *,
        question: str,
        product_id: int | None = None,
        top_k: int | None = None,
        category: KnowledgeCategory | None = None,
        categories: tuple[KnowledgeCategory, ...] | None = None,
    ) -> RAGContext:
        if category is not None:
            categories = (category,)
        return await asyncio.to_thread(
            self.retrieve_sync,
            question=question,
            product_id=product_id,
            top_k=top_k,
            categories=categories,
        )

    def retrieve_sync(
        self,
        *,
        question: str,
        product_id: int | None = None,
        top_k: int | None = None,
        categories: tuple[KnowledgeCategory, ...] | None = None,
    ) -> RAGContext:
        if is_sensitive_retrieval_query(question):
            logger.warning("RAG sensitive query refused before retrieval")
            return RAGContext(
                evidence="",
                citations=[],
                chunks=(),
                grounded=False,
            )

        started_at = time.perf_counter()
        query_embedding = self.embedder.embed_query(question)
        requested_top_k = top_k or self.settings.rag_top_k
        category_values = (
            tuple(category.value for category in categories) if categories is not None else None
        )
        retrieved = self.vector_store.query(
            query_embedding,
            top_k=max(requested_top_k * 4, 20),
            product_id=product_id,
            categories=category_values,
        )
        mode = "vector"
        with observe_span(
            name="rag.retrieve",
            as_type="retriever",
            input={"question": question, "product_id": product_id},
            metadata={"top_k": requested_top_k},
        ) as span:
            relevant = self._select_candidates(
                question=question,
                product_id=product_id,
                categories=category_values,
                retrieved=retrieved,
                requested_top_k=requested_top_k,
            )
            if self.settings.rag_hybrid_enabled and hasattr(self.vector_store, "all_chunks"):
                mode = "hybrid"
            if self.settings.rag_reranker_enabled and self.reranker is not None:
                mode = "hybrid+rerank"
            span.update(
                output={
                    "mode": mode,
                    "citation_count": len(relevant),
                    "files": [chunk.filename for chunk in relevant],
                }
            )
        elapsed = time.perf_counter() - started_at
        RETRIEVAL_LATENCY.labels(mode=mode).observe(elapsed)
        RAG_RETRIEVALS.labels(grounded=str(bool(relevant)).lower(), mode=mode).inc()
        logger.info(
            "RAG retrieval completed mode=%s results=%d product_id=%s duration=%.3fs",
            mode,
            len(retrieved),
            product_id,
            elapsed,
        )
        citations = [self._to_citation(chunk, index) for index, chunk in enumerate(relevant, 1)]
        evidence = "\n\n".join(
            f"[{index}] 来源：{chunk.title}，{chunk.filename}"
            f"{self._location(chunk)}\n{chunk.content}"
            for index, chunk in enumerate(relevant, start=1)
        )
        return RAGContext(
            evidence=evidence,
            citations=citations,
            chunks=tuple(relevant),
            grounded=bool(relevant),
        )

    def _select_candidates(
        self,
        *,
        question: str,
        product_id: int | None,
        categories: tuple[str, ...] | None,
        retrieved: list[RetrievedChunk],
        requested_top_k: int,
    ) -> list[RetrievedChunk]:
        should_use_hybrid = self.settings.rag_hybrid_enabled and hasattr(
            self.vector_store, "all_chunks"
        )
        if not should_use_hybrid:
            relevant = [
                chunk for chunk in retrieved if chunk.similarity >= self.settings.rag_min_similarity
            ]
            return _rerank_chunks(
                question=question,
                chunks=relevant,
                limit=requested_top_k,
            )

        corpus = [
            chunk
            for chunk in self.vector_store.all_chunks()
            if (product_id is None or chunk.product_id in {None, product_id})
            and (categories is None or chunk.category in categories)
        ]
        bm25_hits = BM25Index(corpus).search(
            question,
            top_k=self.settings.rag_bm25_candidates,
        )
        candidates, fusion = _fuse_rrf(
            retrieved=retrieved,
            bm25_hits=bm25_hits,
            minimum_similarity=self.settings.rag_min_similarity,
            rrf_k=self.settings.rag_rrf_k,
            question=question,
        )
        if not candidates:
            return []

        rerank_scores: list[float] | None = None
        if self.settings.rag_reranker_enabled and self.reranker is not None:
            rerank_scores = self.reranker.rank(
                question,
                [chunk.content for chunk in candidates],
            )
            reranked = [
                _replace_retrieval_scores(
                    chunk,
                    fusion_score=fusion[chunk.vector_id],
                    rerank_score=float(score),
                )
                for chunk, score in zip(candidates, rerank_scores, strict=True)
            ]
            candidates = sorted(
                reranked,
                key=lambda chunk: chunk.rerank_score or float("-inf"),
                reverse=True,
            )
        else:
            candidates = sorted(
                candidates,
                key=lambda chunk: fusion.get(chunk.vector_id, 0.0),
                reverse=True,
            )

        selected: list[RetrievedChunk] = []
        selected_documents: set[int] = set()
        deferred: list[RetrievedChunk] = []
        for chunk in candidates:
            if chunk.document_id not in selected_documents:
                selected.append(chunk)
                selected_documents.add(chunk.document_id)
            else:
                deferred.append(chunk)
            if len(selected) == requested_top_k:
                break
        return (selected + deferred)[:requested_top_k]

    @staticmethod
    def _location(chunk: RetrievedChunk) -> str:
        location_parts: list[str] = []
        if chunk.heading:
            location_parts.append(chunk.heading)
        if chunk.page:
            location_parts.append(f"第 {chunk.page} 页")
        return f"，{'，'.join(location_parts)}" if location_parts else ""

    @staticmethod
    def _to_citation(chunk: RetrievedChunk, index: int) -> CitationResponse:
        excerpt = chunk.content if len(chunk.content) <= 240 else f"{chunk.content[:240]}..."
        return CitationResponse(
            document_id=chunk.document_id,
            chunk_id=f"[{index}] {chunk.vector_id}",
            filename=chunk.filename,
            title=chunk.title,
            category=KnowledgeCategory(chunk.category),
            page=chunk.page,
            heading=chunk.heading,
            excerpt=excerpt,
            similarity=round(chunk.similarity, 4),
        )


def is_sensitive_retrieval_query(question: str) -> bool:
    """Reject queries that ask to bypass identity or list cross-user orders."""

    return any(pattern.search(question) for pattern in _SENSITIVE_QUERY_PATTERNS)


def _fuse_rrf(
    *,
    retrieved: list[RetrievedChunk],
    bm25_hits: list[BM25Hit],
    minimum_similarity: float,
    rrf_k: int,
    question: str,
) -> tuple[list[RetrievedChunk], dict[str, float]]:
    vector_ranked = [chunk for chunk in retrieved if chunk.similarity >= minimum_similarity]
    query_terms = set(tokenize_for_search(question))
    lexical_ranked = [
        hit
        for hit in bm25_hits
        if _lexical_overlap_count(query_terms, hit.chunk) >= min(2, len(query_terms))
    ]

    candidates: dict[str, RetrievedChunk] = {chunk.vector_id: chunk for chunk in vector_ranked}
    for rank, hit in enumerate(lexical_ranked, start=1):
        existing = candidates.get(hit.chunk.vector_id)
        candidates[hit.chunk.vector_id] = _replace_retrieval_scores(
            existing or hit.chunk,
            lexical_score=hit.score,
            fusion_score=((1 / (rrf_k + rank)) if existing is None else existing.fusion_score),
        )

    fused: dict[str, float] = {}
    for rank, chunk in enumerate(vector_ranked, start=1):
        fused[chunk.vector_id] = fused.get(chunk.vector_id, 0.0) + 1 / (rrf_k + rank)
    for rank, hit in enumerate(lexical_ranked, start=1):
        fused[hit.chunk.vector_id] = fused.get(hit.chunk.vector_id, 0.0) + 1 / (rrf_k + rank)

    fused_candidates = [
        _replace_retrieval_scores(
            chunk,
            fusion_score=fused[chunk.vector_id],
            vector_similarity=(
                chunk.vector_similarity
                if chunk.vector_similarity is not None
                else chunk.similarity or None
            ),
        )
        for chunk in candidates.values()
    ]
    return fused_candidates, fused


def _replace_retrieval_scores(
    chunk: RetrievedChunk,
    *,
    fusion_score: float | None = None,
    rerank_score: float | None = None,
    lexical_score: float | None = None,
    vector_similarity: float | None = None,
) -> RetrievedChunk:
    return replace(
        chunk,
        fusion_score=(fusion_score if fusion_score is not None else chunk.fusion_score),
        rerank_score=rerank_score if rerank_score is not None else chunk.rerank_score,
        lexical_score=(lexical_score if lexical_score is not None else chunk.lexical_score),
        vector_similarity=(
            vector_similarity if vector_similarity is not None else chunk.vector_similarity
        ),
    )


def _lexical_overlap_count(query_terms: set[str], chunk: RetrievedChunk) -> int:
    if not query_terms:
        return 0
    searchable = " ".join([chunk.title, chunk.heading or "", chunk.filename, chunk.content])
    chunk_terms = set(tokenize_for_search(searchable))
    return len(query_terms.intersection(chunk_terms))


def _rerank_chunks(
    *,
    question: str,
    chunks: list[RetrievedChunk],
    limit: int,
) -> list[RetrievedChunk]:
    terms = {
        match.group(0).lower()
        for match in _LEXICAL_TOKEN_PATTERN.finditer(question)
        if match.group(0).strip()
    }
    if not terms:
        return chunks[:limit]

    def rank(chunk: RetrievedChunk) -> float:
        searchable = " ".join(
            [
                chunk.title,
                chunk.heading or "",
                chunk.filename,
                chunk.content,
            ]
        ).lower()
        overlap = sum(1 for term in terms if term in searchable)
        exact_title_bonus = 0.04 if any(term in chunk.title.lower() for term in terms) else 0
        file_hint_bonus = min(
            sum(
                (0.14 if chunk.filename in filenames else 0)
                for keywords, filenames in _FILE_HINTS.items()
                if any(keyword in question for keyword in keywords)
            ),
            0.3,
        )
        return chunk.similarity + min(overlap * 0.035, 0.21) + exact_title_bonus + file_hint_bonus

    ranked = sorted(chunks, key=rank, reverse=True)
    selected: list[RetrievedChunk] = []
    selected_documents: set[int] = set()
    deferred: list[RetrievedChunk] = []
    for chunk in ranked:
        if chunk.document_id not in selected_documents:
            selected.append(chunk)
            selected_documents.add(chunk.document_id)
        else:
            deferred.append(chunk)
        if len(selected) == limit:
            return selected
    return (selected + deferred)[:limit]
