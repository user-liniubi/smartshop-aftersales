from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from backend.app.rag.vector_store import RetrievedChunk

_CJK_SEGMENT = re.compile(r"[\u3400-\u9fff]+")
_WORD_SEGMENT = re.compile(r"[a-z0-9][a-z0-9_-]*", re.IGNORECASE)


def tokenize_for_search(text: str) -> list[str]:
    """Tokenize Chinese with character bigrams and keep ASCII terms intact."""

    normalized = text.lower()
    tokens = [match.group(0) for match in _WORD_SEGMENT.finditer(normalized)]
    for match in _CJK_SEGMENT.finditer(normalized):
        segment = match.group(0)
        if len(segment) == 1:
            tokens.append(segment)
            continue
        tokens.extend(segment[index : index + 2] for index in range(len(segment) - 1))
    return tokens


@dataclass(frozen=True)
class BM25Hit:
    chunk: RetrievedChunk
    score: float


class BM25Index:
    """Small in-process BM25 index over Chroma's persisted source documents."""

    def __init__(
        self,
        chunks: list[RetrievedChunk],
        *,
        k1: float = 1.5,
        b: float = 0.75,
    ) -> None:
        self.chunks = chunks
        self.k1 = k1
        self.b = b
        self._term_frequencies: list[Counter[str]] = []
        self._document_frequencies: Counter[str] = Counter()
        self._document_lengths: list[int] = []
        for chunk in chunks:
            tokens = tokenize_for_search(
                " ".join(
                    [
                        chunk.title,
                        chunk.heading or "",
                        chunk.filename,
                        chunk.content,
                    ]
                )
            )
            frequencies = Counter(tokens)
            self._term_frequencies.append(frequencies)
            self._document_lengths.append(len(tokens))
            self._document_frequencies.update(frequencies.keys())
        self._average_length = (
            sum(self._document_lengths) / len(self._document_lengths)
            if self._document_lengths
            else 0.0
        )

    def search(self, query: str, *, top_k: int) -> list[BM25Hit]:
        query_terms = tokenize_for_search(query)
        if not query_terms or not self.chunks:
            return []
        document_count = len(self.chunks)
        scored: list[BM25Hit] = []
        for chunk, frequencies, document_length in zip(
            self.chunks,
            self._term_frequencies,
            self._document_lengths,
            strict=True,
        ):
            score = 0.0
            for term in set(query_terms):
                frequency = frequencies.get(term, 0)
                if frequency <= 0:
                    continue
                document_frequency = self._document_frequencies[term]
                inverse_document_frequency = math.log(
                    1 + (document_count - document_frequency + 0.5) / (document_frequency + 0.5)
                )
                normalization = frequency + self.k1 * (
                    1 - self.b + self.b * document_length / (self._average_length or 1)
                )
                score += inverse_document_frequency * frequency * (self.k1 + 1) / normalization
            if score > 0:
                scored.append(BM25Hit(chunk=chunk, score=score))
        return sorted(scored, key=lambda hit: hit.score, reverse=True)[:top_k]
