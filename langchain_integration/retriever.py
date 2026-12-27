"""LangChain retriever backed by FinSight's read-only briefing search."""

from __future__ import annotations

from typing import Any

from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import ConfigDict, Field

from mcp_server.service import FinSightMCPService


class FinSightRetriever(BaseRetriever):
    """Expose hybrid briefing retrieval through LangChain's retriever API.

    The underlying service remains the source of truth for validation,
    ranking, citations, and sample/database data-mode boundaries. This class
    only translates its bounded search result into LangChain documents.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    service: FinSightMCPService
    top_k: int = Field(default=5, ge=1, le=10)
    date_from: str | None = None
    date_to: str | None = None
    symbols: list[str] | None = None

    def _get_relevant_documents(
        self,
        query: str,
        *,
        run_manager: CallbackManagerForRetrieverRun | None = None,
    ) -> list[Document]:
        result = self.service.search_briefings(
            query,
            top_k=self.top_k,
            date_from=self.date_from,
            date_to=self.date_to,
            symbols=self.symbols,
        )
        return [
            Document(
                page_content=hit.excerpt,
                metadata={
                    "source_id": hit.source_id,
                    "citation": hit.citation,
                    "run_date": hit.run_date,
                    "source": hit.source,
                    "symbols": hit.symbols,
                    "score": hit.score,
                    "rank": hit.rank,
                    "method": hit.method,
                    "component_scores": hit.component_scores,
                    "data_mode": result.data_mode,
                    "note": result.note,
                },
            )
            for hit in result.results
        ]

    async def _aget_relevant_documents(
        self,
        query: str,
        *,
        run_manager: Any = None,
    ) -> list[Document]:
        return self._get_relevant_documents(query)
