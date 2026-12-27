"""LangChain structured tools for FinSight's read-only operations."""

from __future__ import annotations

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from mcp_server.service import FinSightMCPService


class SearchBriefingsInput(BaseModel):
    query: str = Field(description="Question or keywords to search in briefing history")
    top_k: int = Field(default=5, ge=1, le=10)
    date_from: str | None = Field(default=None, description="Optional YYYY-MM-DD start date")
    date_to: str | None = Field(default=None, description="Optional YYYY-MM-DD end date")
    symbols: list[str] | None = Field(default=None, description="Optional ticker filters")


class SymbolHistoryInput(BaseModel):
    symbol: str = Field(description="Ticker symbol, for example NVDA")
    limit: int = Field(default=20, ge=1, le=60)
    date_from: str | None = Field(default=None, description="Optional YYYY-MM-DD start date")
    date_to: str | None = Field(default=None, description="Optional YYYY-MM-DD end date")


class CompareSymbolsInput(BaseModel):
    symbols: list[str] = Field(description="Two to five unique ticker symbols")
    limit: int = Field(default=20, ge=1, le=60)


class ExplainIndicatorInput(BaseModel):
    indicator: str = Field(description="One of RSI, MA9, MA20, or MA50")
    symbol: str | None = Field(default=None, description="Optional ticker symbol")


def build_tools(service: FinSightMCPService) -> list[StructuredTool]:
    """Return the four read-only FinSight operations as LangChain tools."""

    def search_briefings(**kwargs):
        return service.search_briefings(**kwargs).model_dump(mode="json")

    def get_symbol_history(**kwargs):
        return service.get_symbol_history(**kwargs).model_dump(mode="json")

    def compare_symbols(**kwargs):
        return service.compare_symbols(**kwargs).model_dump(mode="json")

    def explain_indicator(**kwargs):
        return service.explain_indicator(**kwargs).model_dump(mode="json")

    return [
        StructuredTool.from_function(
            func=search_briefings,
            name="search_briefings",
            description="Search FinSight briefing history with hybrid retrieval and citations.",
            args_schema=SearchBriefingsInput,
        ),
        StructuredTool.from_function(
            func=get_symbol_history,
            name="get_symbol_history",
            description="Get bounded price and indicator history for one symbol.",
            args_schema=SymbolHistoryInput,
        ),
        StructuredTool.from_function(
            func=compare_symbols,
            name="compare_symbols",
            description="Compare latest price, window return, RSI, and MA20 for 2-5 symbols.",
            args_schema=CompareSymbolsInput,
        ),
        StructuredTool.from_function(
            func=explain_indicator,
            name="explain_indicator",
            description="Explain RSI or a moving average, optionally with a symbol's latest value.",
            args_schema=ExplainIndicatorInput,
        ),
    ]
