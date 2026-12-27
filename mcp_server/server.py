"""Official MCP Python SDK v2 stdio server for read-only FinSight tools.

Run in safe sample mode:
    python -m mcp_server.server

Explicit database mode (read-only SELECT queries only):
    FINSIGHT_MCP_DATA_MODE=database python -m mcp_server.server

Stdout is the MCP wire in stdio mode, so application logging is configured to
stderr by the SDK/logging defaults and tool code must not print to stdout.
"""

from __future__ import annotations

import logging
from typing import Annotated

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from mcp_server.service import (
    BriefingSearchResult,
    CompareSymbolsResult,
    FinSightMCPService,
    IndicatorExplanationResult,
    SymbolHistoryResult,
)

_READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)


def build_server(service: FinSightMCPService | None = None) -> MCPServer:
    """Build the MCP server around an injectable read-only service."""

    tool_service = service or FinSightMCPService.from_environment()
    server = MCPServer(
        "FinSight",
        title="FinSight read-only market briefing tools",
        description=(
            "Search FinSight briefing evidence and inspect stored symbol history. "
            "Sample mode is the default; database mode is explicit and read-only."
        ),
        instructions=(
            "Use search_briefings for narrative/market questions, get_symbol_history "
            "for one symbol's stored points, compare_symbols for two to five symbols, "
            "and explain_indicator for RSI/MA definitions and latest values. "
            "Preserve citations in answers and do not present sample data as live."
        ),
        version="0.1.0",
    )

    @server.tool(
        title="Search FinSight briefings",
        description=(
            "Search briefing chunks with evaluated hybrid BM25 + TF-IDF retrieval "
            "and a feature reranker. Returns bounded, cited excerpts."
        ),
        annotations=_READ_ONLY,
    )
    def search_briefings(
        query: Annotated[str, Field(min_length=3, max_length=500)],
        top_k: Annotated[int, Field(ge=1, le=10)] = 5,
        date_from: str | None = None,
        date_to: str | None = None,
        symbols: Annotated[list[str] | None, Field(max_length=10)] = None,
    ) -> BriefingSearchResult:
        return tool_service.search_briefings(
            query=query,
            top_k=top_k,
            date_from=date_from,
            date_to=date_to,
            symbols=symbols,
        )

    @server.tool(
        title="Get symbol history",
        description="Return bounded stored price/indicator points for one symbol.",
        annotations=_READ_ONLY,
    )
    def get_symbol_history(
        symbol: Annotated[str, Field(min_length=1, max_length=16)],
        limit: Annotated[int, Field(ge=1, le=60)] = 20,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> SymbolHistoryResult:
        return tool_service.get_symbol_history(
            symbol=symbol,
            limit=limit,
            date_from=date_from,
            date_to=date_to,
        )

    @server.tool(
        title="Compare symbols",
        description=(
            "Compare two to five symbols using latest stored price, window return, "
            "RSI, MA20, and price versus MA20."
        ),
        annotations=_READ_ONLY,
    )
    def compare_symbols(
        symbols: Annotated[list[str], Field(min_length=2, max_length=5)],
        limit: Annotated[int, Field(ge=1, le=60)] = 20,
    ) -> CompareSymbolsResult:
        return tool_service.compare_symbols(symbols=symbols, limit=limit)

    @server.tool(
        title="Explain technical indicator",
        description="Explain RSI, MA9, MA20, or MA50 and optionally include a symbol's latest value.",
        annotations=_READ_ONLY,
    )
    def explain_indicator(
        indicator: Annotated[str, Field(min_length=2, max_length=8)],
        symbol: Annotated[str | None, Field(max_length=16)] = None,
    ) -> IndicatorExplanationResult:
        return tool_service.explain_indicator(indicator=indicator, symbol=symbol)

    return server


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    build_server().run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
