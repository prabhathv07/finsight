import asyncio
import datetime as dt

import pytest

from core import db
from core.models import Base, Briefing, BriefingChunk, Indicator, RawQuote
from mcp_server.server import build_server
from mcp_server.service import FinSightMCPService, ToolInputError


@pytest.fixture
def service():
    return FinSightMCPService(data_mode="sample")


def test_sample_search_is_bounded_and_cited(service):
    result = service.search_briefings("How did semiconductors perform?", top_k=3)
    assert result.status == "ok"
    assert result.data_mode == "sample"
    assert len(result.results) == 3
    assert result.citations
    assert all(hit.citation == f"[{hit.source_id}]" for hit in result.results)
    assert "not live market data" in result.note


def test_sample_search_filters_date_and_symbol(service):
    result = service.search_briefings(
        "semiconductors",
        top_k=5,
        date_from="2026-06-20",
        date_to="2026-06-20",
        symbols=["SOXX"],
    )
    assert result.results
    assert all(hit.run_date == "2026-06-20" for hit in result.results)
    assert all("SOXX" in hit.symbols for hit in result.results)


@pytest.mark.parametrize(
    "call",
    [
        lambda service: service.search_briefings("x"),
        lambda service: service.search_briefings("semiconductors", top_k=11),
        lambda service: service.search_briefings(
            "semiconductors", date_from="2026-06-21", date_to="2026-06-20"
        ),
        lambda service: service.get_symbol_history("NVDA; DROP TABLE briefings"),
        lambda service: service.get_symbol_history("NVDA", limit=61),
        lambda service: service.compare_symbols(["NVDA"]),
        lambda service: service.compare_symbols(["NVDA", "NVDA"]),
        lambda service: service.explain_indicator("MACD"),
    ],
)
def test_tool_input_validation(service, call):
    with pytest.raises(ToolInputError):
        call(service)


def test_symbol_history_compare_and_indicator(service):
    history = service.get_symbol_history("nvda", limit=3)
    assert history.symbol == "NVDA"
    assert len(history.points) == 3
    assert history.points[-1].run_date == "2026-06-20"
    assert history.citations[-1].source_id == history.points[-1].source_id

    comparison = service.compare_symbols(["NVDA", "MSFT"], limit=6)
    assert comparison.status == "ok"
    assert [item.symbol for item in comparison.comparisons] == ["NVDA", "MSFT"]
    assert all(item.window_return_pct is not None for item in comparison.comparisons)
    assert comparison.citations

    explanation = service.explain_indicator("RSI", "MSFT")
    assert explanation.latest_value == 18.6
    assert "oversold" in explanation.interpretation
    assert explanation.citations[0].source == "indicator_definition"


def test_unknown_symbol_returns_no_results_not_fabricated_data(service):
    history = service.get_symbol_history("ZZZZ")
    assert history.status == "no_results"
    assert history.points == []
    comparison = service.compare_symbols(["NVDA", "ZZZZ"])
    assert comparison.status == "partial"


def test_database_mode_reads_chunks_quotes_and_indicators(tmp_path):
    url = f"sqlite:///{tmp_path/'mcp.db'}"
    engine = db.reset_engine_for_tests(url)
    Base.metadata.create_all(engine)
    factory = db.get_session_factory()
    session = factory()
    briefing = Briefing(
        run_date=dt.date(2026, 6, 20),
        created_at=dt.datetime.now(dt.UTC),
        model_name="fake",
        summary_input="SOXX semiconductors rallied",
        llm_output="Chip shares led the market.",
        latency_ms=1,
        status="ok",
    )
    session.add(briefing)
    session.flush()
    session.add(
        BriefingChunk(
            briefing_id=briefing.id,
            run_date=briefing.run_date,
            chunk_index=0,
            source="commentary",
            content="SOXX semiconductors and NVDA chip shares rallied on AI demand.",
            embedding=[0.1, 0.2],
            embed_model="fake",
            created_at=dt.datetime.now(dt.UTC),
        )
    )
    session.add(
        RawQuote(
            run_date=briefing.run_date,
            captured_at=dt.datetime.now(dt.UTC),
            category="watchlist",
            symbol="NVDA",
            price=205.0,
            change=4.0,
            change_pct=2.0,
            volume=1000,
            extra={},
        )
    )
    session.add(
        Indicator(
            run_date=briefing.run_date,
            symbol="NVDA",
            computed_at=dt.datetime.now(dt.UTC),
            rsi=49.9,
            ma9=203.0,
            ma20=211.68,
            ma50=190.0,
            sparkline="▁▂█",
        )
    )
    session.commit()
    session.close()

    database_service = FinSightMCPService(data_mode="database", session_factory=factory)
    search = database_service.search_briefings("semiconductor chip rally", top_k=2)
    assert search.status == "ok"
    assert search.results[0].source_id.startswith("briefing-chunk:")
    history = database_service.get_symbol_history("NVDA", limit=5)
    assert history.points[0].price == 205.0
    assert history.points[0].rsi == 49.9


def test_mcp_server_lists_read_only_tools_and_calls_search(service):
    async def run():
        server = build_server(service)
        tools = await server.list_tools()
        assert [tool.name for tool in tools] == [
            "search_briefings",
            "get_symbol_history",
            "compare_symbols",
            "explain_indicator",
        ]
        assert all(tool.annotations.read_only_hint for tool in tools)
        result = await server.call_tool(
            "search_briefings",
            {"query": "How did semiconductors perform?", "top_k": 2},
        )
        assert not result.is_error
        assert result.structured_content["status"] == "ok"
        assert len(result.structured_content["results"]) == 2
        assert result.structured_content["citations"]

    asyncio.run(run())
