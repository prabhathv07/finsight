"""Read-only FinSight tool service behind the MCP server.

Two data modes are supported:

* ``sample`` (default): deterministic fixture briefings and market history.
  This is the safe demo/evaluation mode and needs no database or secret.
* ``database``: explicit opt-in read-only SQLAlchemy queries against the
  configured FinSight database. The service only issues SELECT statements.

The MCP layer does not call Gemini, does not write data, and does not change
the token-gated production ``/ask`` endpoint.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select

from core.models import BriefingChunk, Indicator, RawQuote
from evaluation.retrieval import Document, RetrievalIndex
from evaluation.run_retrieval import load_dataset
from ingestion.universe import all_symbols

logger = logging.getLogger("finsight.mcp")
_SYMBOL_RE = re.compile(r"^\^?[A-Z0-9][A-Z0-9.-]{0,11}(=F)?$")
_MAX_DATABASE_CHUNKS = 5000


class ToolInputError(ValueError):
    """Safe, user-facing validation error for MCP tool inputs."""


class Citation(BaseModel):
    source_id: str
    citation: str
    run_date: str | None = None
    source: str | None = None


class BriefingSearchHit(BaseModel):
    source_id: str
    citation: str
    run_date: str
    source: str
    symbols: list[str]
    score: float
    rank: int
    method: str
    component_scores: dict[str, float]
    excerpt: str


class BriefingSearchResult(BaseModel):
    status: Literal["ok", "no_results"] = "ok"
    data_mode: str
    query: str
    method: str = "hybrid_rerank"
    results: list[BriefingSearchHit] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    note: str


class MarketPoint(BaseModel):
    source_id: str
    citation: str
    run_date: str
    symbol: str
    price: float | None = None
    change_pct: float | None = None
    rsi: float | None = None
    ma9: float | None = None
    ma20: float | None = None
    ma50: float | None = None
    sparkline: str | None = None


class SymbolHistoryResult(BaseModel):
    status: Literal["ok", "no_results"] = "ok"
    data_mode: str
    symbol: str
    points: list[MarketPoint] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    note: str


class SymbolComparison(BaseModel):
    symbol: str
    latest_date: str | None = None
    latest_price: float | None = None
    latest_change_pct: float | None = None
    window_return_pct: float | None = None
    rsi: float | None = None
    ma20: float | None = None
    price_vs_ma20_pct: float | None = None
    citations: list[Citation] = Field(default_factory=list)


class CompareSymbolsResult(BaseModel):
    status: Literal["ok", "partial", "no_results"] = "ok"
    data_mode: str
    comparisons: list[SymbolComparison] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    note: str


class IndicatorExplanationResult(BaseModel):
    status: Literal["ok", "no_results"] = "ok"
    data_mode: str
    indicator: str
    symbol: str | None = None
    explanation: str
    interpretation: str
    latest_value: float | None = None
    latest_date: str | None = None
    citations: list[Citation] = Field(default_factory=list)
    note: str


_INDICATOR_INFO = {
    "RSI": (
        "Relative Strength Index (RSI-14) compares average gains with average losses over 14 periods on a 0-100 scale.",
        "Readings above 70 are commonly treated as overbought and below 30 as oversold; trend context still matters.",
    ),
    "MA9": (
        "MA9 is the simple moving average of the last 9 closing prices.",
        "Price above MA9 suggests short-term strength; below it suggests short-term weakness.",
    ),
    "MA20": (
        "MA20 is the simple moving average of the last 20 closing prices.",
        "Price above MA20 suggests a positive one-month trend; below it suggests a weaker trend.",
    ),
    "MA50": (
        "MA50 is the simple moving average of the last 50 closing prices.",
        "Price above MA50 suggests a stronger medium-term trend; below it suggests medium-term weakness.",
    ),
}


def _validate_query(query: str) -> str:
    cleaned = " ".join((query or "").split())
    if len(cleaned) < 3:
        raise ToolInputError("query must contain at least 3 characters")
    if len(cleaned) > 500:
        raise ToolInputError("query must contain at most 500 characters")
    return cleaned


def _validate_top_k(top_k: int) -> int:
    if not 1 <= int(top_k) <= 10:
        raise ToolInputError("top_k must be between 1 and 10")
    return int(top_k)


def _validate_limit(limit: int) -> int:
    if not 1 <= int(limit) <= 60:
        raise ToolInputError("limit must be between 1 and 60")
    return int(limit)


def _parse_date(value: str | None, field: str) -> dt.date | None:
    if value is None:
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ToolInputError(f"{field} must use YYYY-MM-DD format") from exc


def _validate_date_range(date_from: str | None, date_to: str | None):
    start = _parse_date(date_from, "date_from")
    end = _parse_date(date_to, "date_to")
    if start and end:
        if start > end:
            raise ToolInputError("date_from must be on or before date_to")
        if (end - start).days > 3660:
            raise ToolInputError("date range must not exceed 3660 days")
    return start, end


def normalize_symbol(symbol: str) -> str:
    cleaned = (symbol or "").strip().upper()
    if not _SYMBOL_RE.fullmatch(cleaned):
        raise ToolInputError(f"invalid symbol: {symbol!r}")
    return cleaned


@contextmanager
def _observed(tool: str):
    started = time.perf_counter()
    try:
        yield
    except Exception:
        logger.warning(
            "mcp_tool_failed tool=%s duration_ms=%.2f",
            tool,
            (time.perf_counter() - started) * 1000,
        )
        raise
    else:
        logger.info(
            "mcp_tool_completed tool=%s duration_ms=%.2f",
            tool,
            (time.perf_counter() - started) * 1000,
        )


class FinSightMCPService:
    """Bounded, read-only operations exposed as MCP tools."""

    def __init__(self, *, data_mode: str = "sample", session_factory=None):
        if data_mode not in {"sample", "database"}:
            raise ValueError("data_mode must be 'sample' or 'database'")
        self.data_mode = data_mode
        self.session_factory = session_factory
        self._sample_documents: list[Document] | None = None
        self._sample_points: list[MarketPoint] | None = None

    @classmethod
    def from_environment(cls) -> FinSightMCPService:
        import os

        mode = os.getenv("FINSIGHT_MCP_DATA_MODE", "sample").strip().lower()
        if mode == "database":
            # Imported only for explicit database mode so sample mode cannot
            # accidentally touch the configured production database.
            from core.db import get_session_factory

            return cls(data_mode=mode, session_factory=get_session_factory())
        return cls(data_mode=mode)

    @property
    def _note(self) -> str:
        if self.data_mode == "sample":
            return "Sample fixture data; not live market data or production briefing history."
        return "Read-only database results; verify freshness from run_date before acting."

    def _load_sample_documents(self) -> list[Document]:
        if self._sample_documents is None:
            self._sample_documents = load_dataset()["_documents"]
        return self._sample_documents

    def _load_sample_points(self) -> list[MarketPoint]:
        if self._sample_points is None:
            path = Path(__file__).with_name("sample_market_history.json")
            data = json.loads(path.read_text(encoding="utf-8"))
            self._sample_points = [
                MarketPoint(citation=f"[{row['source_id']}]", **row)
                for row in data["rows"]
            ]
        return self._sample_points

    def _database_session(self):
        if self.session_factory is None:
            raise ToolInputError("database mode requires a session factory")
        return self.session_factory()

    def _documents_from_database(self, start, end) -> list[Document]:
        session = self._database_session()
        try:
            statement = select(BriefingChunk).order_by(
                BriefingChunk.run_date.desc(), BriefingChunk.chunk_index
            )
            if start:
                statement = statement.where(BriefingChunk.run_date >= start)
            if end:
                statement = statement.where(BriefingChunk.run_date <= end)
            chunks = session.scalars(statement.limit(_MAX_DATABASE_CHUNKS)).all()
            known = all_symbols()
            documents = []
            for chunk in chunks:
                upper_text = chunk.content.upper()
                symbols = tuple(symbol for symbol in known if symbol in upper_text)
                documents.append(
                    Document(
                        source_id=f"briefing-chunk:{chunk.id}",
                        run_date=chunk.run_date.isoformat(),
                        source=chunk.source,
                        text=chunk.content,
                        symbols=symbols,
                    )
                )
            return documents
        finally:
            session.close()

    def search_briefings(
        self,
        query: str,
        top_k: int = 5,
        date_from: str | None = None,
        date_to: str | None = None,
        symbols: list[str] | None = None,
    ) -> BriefingSearchResult:
        with _observed("search_briefings"):
            cleaned_query = _validate_query(query)
            bounded_top_k = _validate_top_k(top_k)
            start, end = _validate_date_range(date_from, date_to)
            wanted_symbols = {normalize_symbol(symbol) for symbol in (symbols or [])}
            if len(wanted_symbols) > 10:
                raise ToolInputError("symbols must contain at most 10 entries")

            if self.data_mode == "sample":
                documents = self._load_sample_documents()
            else:
                documents = self._documents_from_database(start, end)

            filtered = []
            for doc in documents:
                doc_date = dt.date.fromisoformat(doc.run_date)
                if start and doc_date < start:
                    continue
                if end and doc_date > end:
                    continue
                if wanted_symbols and not wanted_symbols.intersection(doc.symbols):
                    continue
                filtered.append(doc)

            results = RetrievalIndex(filtered).search(
                cleaned_query, method="hybrid_rerank", top_k=bounded_top_k
            )
            hits = [BriefingSearchHit(**result.as_dict()) for result in results]
            citations = [
                Citation(
                    source_id=hit.source_id,
                    citation=hit.citation,
                    run_date=hit.run_date,
                    source=hit.source,
                )
                for hit in hits
            ]
            logger.info(
                "mcp_search_results data_mode=%s query_chars=%d results=%d",
                self.data_mode,
                len(cleaned_query),
                len(hits),
            )
            return BriefingSearchResult(
                status="ok" if hits else "no_results",
                data_mode=self.data_mode,
                query=cleaned_query,
                results=hits,
                citations=citations,
                note=self._note,
            )

    def _points_from_database(self, symbol: str, limit: int, start, end) -> list[MarketPoint]:
        session = self._database_session()
        try:
            quote_statement = (
                select(RawQuote)
                .where(RawQuote.symbol == symbol)
                .order_by(RawQuote.run_date.desc(), RawQuote.captured_at.desc())
            )
            if start:
                quote_statement = quote_statement.where(RawQuote.run_date >= start)
            if end:
                quote_statement = quote_statement.where(RawQuote.run_date <= end)
            quotes = session.scalars(quote_statement.limit(limit * 5)).all()

            # The same symbol can appear in multiple categories on one date.
            # Keep the most recently captured row per date.
            by_date: dict[dt.date, RawQuote] = {}
            for quote in quotes:
                by_date.setdefault(quote.run_date, quote)
            selected_dates = sorted(by_date, reverse=True)[:limit]

            indicators = {}
            if selected_dates:
                rows = session.scalars(
                    select(Indicator).where(
                        Indicator.symbol == symbol,
                        Indicator.run_date.in_(selected_dates),
                    )
                ).all()
                indicators = {row.run_date: row for row in rows}

            points = []
            for run_date in sorted(selected_dates):
                quote = by_date[run_date]
                indicator = indicators.get(run_date)
                source_id = f"raw-quote:{quote.id}"
                points.append(
                    MarketPoint(
                        source_id=source_id,
                        citation=f"[{source_id}]",
                        run_date=run_date.isoformat(),
                        symbol=symbol,
                        price=quote.price,
                        change_pct=quote.change_pct,
                        rsi=indicator.rsi if indicator else None,
                        ma9=indicator.ma9 if indicator else None,
                        ma20=indicator.ma20 if indicator else None,
                        ma50=indicator.ma50 if indicator else None,
                        sparkline=indicator.sparkline if indicator else None,
                    )
                )
            return points
        finally:
            session.close()

    def get_symbol_history(
        self,
        symbol: str,
        limit: int = 20,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> SymbolHistoryResult:
        with _observed("get_symbol_history"):
            normalized = normalize_symbol(symbol)
            bounded_limit = _validate_limit(limit)
            start, end = _validate_date_range(date_from, date_to)
            if self.data_mode == "sample":
                points = [
                    point
                    for point in self._load_sample_points()
                    if point.symbol == normalized
                    and (start is None or dt.date.fromisoformat(point.run_date) >= start)
                    and (end is None or dt.date.fromisoformat(point.run_date) <= end)
                ]
                points = sorted(points, key=lambda point: point.run_date)[-bounded_limit:]
            else:
                points = self._points_from_database(normalized, bounded_limit, start, end)
            citations = [
                Citation(
                    source_id=point.source_id,
                    citation=point.citation,
                    run_date=point.run_date,
                    source="market_history",
                )
                for point in points
            ]
            return SymbolHistoryResult(
                status="ok" if points else "no_results",
                data_mode=self.data_mode,
                symbol=normalized,
                points=points,
                citations=citations,
                note=self._note,
            )

    def compare_symbols(
        self, symbols: list[str], limit: int = 20
    ) -> CompareSymbolsResult:
        with _observed("compare_symbols"):
            if not 2 <= len(symbols or []) <= 5:
                raise ToolInputError("symbols must contain between 2 and 5 entries")
            normalized = [normalize_symbol(symbol) for symbol in symbols]
            if len(set(normalized)) != len(normalized):
                raise ToolInputError("symbols must be unique")
            bounded_limit = _validate_limit(limit)

            comparisons = []
            all_citations: list[Citation] = []
            for symbol in normalized:
                history = self.get_symbol_history(symbol, limit=bounded_limit)
                points = history.points
                if not points:
                    comparisons.append(SymbolComparison(symbol=symbol))
                    continue
                first, latest = points[0], points[-1]
                window_return = None
                if first.price and latest.price:
                    window_return = (latest.price / first.price - 1.0) * 100.0
                price_vs_ma20 = None
                if latest.price and latest.ma20:
                    price_vs_ma20 = (latest.price / latest.ma20 - 1.0) * 100.0
                citations = [history.citations[0], history.citations[-1]]
                # Avoid duplicating the same citation for a one-point window.
                citations = list({citation.source_id: citation for citation in citations}.values())
                comparisons.append(
                    SymbolComparison(
                        symbol=symbol,
                        latest_date=latest.run_date,
                        latest_price=latest.price,
                        latest_change_pct=latest.change_pct,
                        window_return_pct=round(window_return, 4)
                        if window_return is not None
                        else None,
                        rsi=latest.rsi,
                        ma20=latest.ma20,
                        price_vs_ma20_pct=round(price_vs_ma20, 4)
                        if price_vs_ma20 is not None
                        else None,
                        citations=citations,
                    )
                )
                all_citations.extend(citations)

            found = sum(1 for item in comparisons if item.latest_date)
            status = "ok" if found == len(comparisons) else "partial" if found else "no_results"
            return CompareSymbolsResult(
                status=status,
                data_mode=self.data_mode,
                comparisons=comparisons,
                citations=all_citations,
                note=self._note,
            )

    def explain_indicator(
        self, indicator: str, symbol: str | None = None
    ) -> IndicatorExplanationResult:
        with _observed("explain_indicator"):
            normalized_indicator = (indicator or "").strip().upper()
            if normalized_indicator not in _INDICATOR_INFO:
                raise ToolInputError("indicator must be one of RSI, MA9, MA20, MA50")
            explanation, interpretation = _INDICATOR_INFO[normalized_indicator]
            normalized_symbol = normalize_symbol(symbol) if symbol else None
            latest_value = None
            latest_date = None
            definition_id = f"finsight-indicator-definition:{normalized_indicator}"
            citations: list[Citation] = [
                Citation(
                    source_id=definition_id,
                    citation=f"[{definition_id}]",
                    source="indicator_definition",
                )
            ]
            status: Literal["ok", "no_results"] = "ok"
            if normalized_symbol:
                history = self.get_symbol_history(normalized_symbol, limit=1)
                if history.points:
                    point = history.points[-1]
                    latest_value = getattr(point, normalized_indicator.lower())
                    latest_date = point.run_date
                    citations = [*citations, *history.citations]
                    if normalized_indicator == "RSI" and latest_value is not None:
                        if latest_value >= 70:
                            interpretation += f" {normalized_symbol} is currently in the overbought zone."
                        elif latest_value <= 30:
                            interpretation += f" {normalized_symbol} is currently in the oversold zone."
                        else:
                            interpretation += f" {normalized_symbol} is currently in the neutral zone."
                else:
                    status = "no_results"
            return IndicatorExplanationResult(
                status=status,
                data_mode=self.data_mode,
                indicator=normalized_indicator,
                symbol=normalized_symbol,
                explanation=explanation,
                interpretation=interpretation,
                latest_value=latest_value,
                latest_date=latest_date,
                citations=citations,
                note=self._note,
            )
