from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sentence_transformers import CrossEncoder


class BgeRerankerProvider:
    """Lazy CPU-friendly cross-encoder reranker."""

    def __init__(
        self,
        model_name: str,
        *,
        device: str = "cpu",
        local_files_only: bool = False,
    ) -> None:
        self.model_name = model_name
        self.device = device
        self.local_files_only = local_files_only
        self._model: CrossEncoder | None = None

    def _get_model(self) -> CrossEncoder:
        if self._model is None:
            from sentence_transformers import CrossEncoder

            self._model = CrossEncoder(
                self.model_name,
                device=self.device,
                local_files_only=self.local_files_only,
            )
        return self._model

    def rank(self, query: str, documents: Sequence[str]) -> list[float]:
        if not documents:
            return []
        scores = self._get_model().predict([[query, document] for document in documents])
        return [float(score) for score in scores]
