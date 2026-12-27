"""Deterministic offline agent router for FinSight MCP tools.

This is intentionally labeled a deterministic router/mock, not an LLM agent.
It provides a reproducible baseline for tool selection and grounded response
composition. An LLM router can implement the same ``route`` contract later,
behind an explicit environment flag and with the same labeled evaluation.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Literal

from ingestion.universe import all_symbols
from mcp_server.service import FinSightMCPService, ToolInputError

ToolName = Literal[
    "search_briefings", "get_symbol_history", "compare_symbols", "explain_indicator"
]

_SYMBOL_ALIASES = {
    "nvidia": "NVDA",
    "microsoft": "MSFT",
    "apple": "AAPL",
    "amazon": "AMZN",
    "meta": "META",
    "alphabet": "GOOGL",
    "google": "GOOGL",
    "tesla": "TSLA",
    "jpmorgan": "JPM",
    "semiconductors": "SOXX",
    "semiconductor": "SOXX",
    "energy": "XLE",
    "gold": "GC=F",
    "vix": "^VIX",
    "volatility": "^VIX",
}


@dataclass(frozen=True)
class ToolCall:
    tool: ToolName
    arguments: dict = field(default_factory=dict)


@dataclass(frozen=True)
class AgentResponse:
    question: str
    tool_call: ToolCall
    answer: str
    citations: list[dict]
    grounded: bool
    router: str = "deterministic"

    def as_dict(self) -> dict:
        return {
            "question": self.question,
            "tool": self.tool_call.tool,
            "arguments": self.tool_call.arguments,
            "answer": self.answer,
            "citations": self.citations,
            "grounded": self.grounded,
            "router": self.router,
        }


def extract_symbols(question: str) -> list[str]:
    """Extract known FinSight symbols and a few company aliases, in order."""

    text = question or ""
    upper = text.upper()
    lower = text.lower()
    found: list[tuple[int, str]] = []
    for symbol in all_symbols():
        match = re.search(rf"(?<![A-Z0-9]){re.escape(symbol)}(?![A-Z0-9])", upper)
        if match:
            found.append((match.start(), symbol))
    for alias, symbol in _SYMBOL_ALIASES.items():
        match = re.search(rf"\b{re.escape(alias)}\b", lower)
        if match:
            found.append((match.start(), symbol))
    # Preserve unknown uppercase ticker candidates so history/compare calls
    # can return an explicit no-results/partial result instead of silently
    # searching briefings for a symbol the service does not have.
    ignored = {
        "AI",
        "AWS",
        "CEO",
        "ETF",
        "MA",
        "RSI",
        "SHOW",
        "WHAT",
        "WHEN",
        "WHICH",
    }
    for match in re.finditer(r"\b[A-Z]{2,5}\b", text):
        candidate = match.group(0)
        if candidate not in ignored:
            found.append((match.start(), candidate))
    ordered = []
    for _, symbol in sorted(found):
        if symbol not in ordered:
            ordered.append(symbol)
    return ordered


class DeterministicAgent:
    """Rule-based tool selector plus citation-preserving response composer."""

    def __init__(self, service: FinSightMCPService):
        self.service = service

    @classmethod
    def from_environment(cls, service: FinSightMCPService) -> DeterministicAgent:
        mode = os.getenv("FINSIGHT_AGENT_MODE", "deterministic").strip().lower()
        if mode != "deterministic":
            raise RuntimeError(
                "Only FINSIGHT_AGENT_MODE=deterministic is implemented in this proof; "
                "an LLM router must be added explicitly and evaluated on the same cases."
            )
        return cls(service)

    def route(self, question: str) -> ToolCall:
        cleaned = " ".join((question or "").split())
        if len(cleaned) < 3:
            raise ToolInputError("question must contain at least 3 characters")
        if len(cleaned) > 500:
            raise ToolInputError("question must contain at most 500 characters")
        lower = cleaned.lower()
        symbols = extract_symbols(cleaned)

        indicator_match = re.search(r"\b(rsi|ma9|ma20|ma50)\b", lower)
        if indicator_match and any(
            phrase in lower
            for phrase in ("explain", "what does", "what is", "meaning", "interpret")
        ):
            return ToolCall(
                "explain_indicator",
                {
                    "indicator": indicator_match.group(1).upper(),
                    "symbol": symbols[0] if symbols else None,
                },
            )

        if len(symbols) >= 2 and any(
            phrase in lower for phrase in ("compare", "versus", " vs ", "against", "relative to")
        ):
            return ToolCall("compare_symbols", {"symbols": symbols[:5], "limit": 20})

        if symbols and any(
            phrase in lower
            for phrase in (
                "history",
                "recent prices",
                "price trend",
                "trending",
                "last ",
                "past ",
                "recent sessions",
            )
        ):
            return ToolCall(
                "get_symbol_history", {"symbol": symbols[0], "limit": 20}
            )

        arguments: dict = {"query": cleaned, "top_k": 5}
        # Only pass a symbol filter when the user explicitly names one or two
        # symbols; broad sector questions should search the full corpus.
        if 1 <= len(symbols) <= 2:
            arguments["symbols"] = symbols
        return ToolCall("search_briefings", arguments)

    def answer(self, question: str) -> AgentResponse:
        call = self.route(question)
        if call.tool == "search_briefings":
            result = self.service.search_briefings(**call.arguments)
            if not result.results:
                return AgentResponse(
                    question=question,
                    tool_call=call,
                    answer="I could not find relevant briefing evidence for that question.",
                    citations=[],
                    grounded=False,
                )
            evidence = " ".join(
                f"{hit.excerpt} {hit.citation}" for hit in result.results[:3]
            )
            return AgentResponse(
                question=question,
                tool_call=call,
                answer=f"Based on the retrieved briefings: {evidence}",
                citations=[citation.model_dump() for citation in result.citations[:3]],
                grounded=True,
            )

        if call.tool == "get_symbol_history":
            result = self.service.get_symbol_history(**call.arguments)
            if not result.points:
                return AgentResponse(
                    question=question,
                    tool_call=call,
                    answer=f"I could not find stored history for {result.symbol}.",
                    citations=[],
                    grounded=False,
                )
            latest = result.points[-1]
            first = result.points[0]
            answer = (
                f"{result.symbol} latest stored point is {latest.run_date}: "
                f"price {latest.price}, change {latest.change_pct}%, RSI {latest.rsi} "
                f"{latest.citation}. The returned window starts {first.run_date} {first.citation}."
            )
            return AgentResponse(
                question=question,
                tool_call=call,
                answer=answer,
                citations=[citation.model_dump() for citation in result.citations],
                grounded=True,
            )

        if call.tool == "compare_symbols":
            result = self.service.compare_symbols(**call.arguments)
            usable = [item for item in result.comparisons if item.latest_date]
            if not usable:
                return AgentResponse(
                    question=question,
                    tool_call=call,
                    answer="I could not find stored history for those symbols.",
                    citations=[],
                    grounded=False,
                )
            parts = []
            for item in usable:
                citation = item.citations[-1].citation if item.citations else ""
                parts.append(
                    f"{item.symbol}: latest {item.latest_price} on {item.latest_date}, "
                    f"window return {item.window_return_pct}%, RSI {item.rsi} {citation}"
                )
            return AgentResponse(
                question=question,
                tool_call=call,
                answer="; ".join(parts) + ".",
                citations=[citation.model_dump() for citation in result.citations],
                grounded=True,
            )

        result = self.service.explain_indicator(**call.arguments)
        definition_citation = result.citations[0].citation if result.citations else ""
        answer = f"{result.explanation} {result.interpretation} {definition_citation}".strip()
        if result.symbol and result.latest_value is not None:
            citation = result.citations[-1].citation if result.citations else ""
            answer += (
                f" Latest {result.symbol} {result.indicator} is "
                f"{result.latest_value} on {result.latest_date} {citation}."
            )
        return AgentResponse(
            question=question,
            tool_call=call,
            answer=answer,
            citations=[citation.model_dump() for citation in result.citations],
            grounded=bool(result.citations) if result.symbol else True,
        )
