import pytest

from evaluation.run_agent import evaluate_agent, render_markdown
from mcp_server.agent import DeterministicAgent, extract_symbols
from mcp_server.service import FinSightMCPService


@pytest.fixture
def agent():
    return DeterministicAgent(FinSightMCPService(data_mode="sample"))


@pytest.mark.parametrize(
    ("question", "tool"),
    [
        ("How did semiconductors perform?", "search_briefings"),
        ("Show NVDA history for recent sessions", "get_symbol_history"),
        ("Compare NVDA versus MSFT", "compare_symbols"),
        ("Explain what RSI means for NVDA", "explain_indicator"),
    ],
)
def test_deterministic_router_selects_expected_tool(agent, question, tool):
    assert agent.route(question).tool == tool


def test_extract_symbols_preserves_order_and_unknown_ticker():
    assert extract_symbols("Compare NVDA versus ZZZZ") == ["NVDA", "ZZZZ"]
    assert extract_symbols("How did Nvidia and Microsoft trade?") == ["NVDA", "MSFT"]


def test_agent_answers_with_citations_and_abstains(agent):
    grounded = agent.answer("How did semiconductors perform?")
    assert grounded.grounded
    assert grounded.citations
    assert grounded.citations[0]["citation"] in grounded.answer

    abstained = agent.answer(
        "What did the briefings say about quantum computing breakthroughs?"
    )
    assert not abstained.grounded
    assert abstained.citations == []
    assert "could not find" in abstained.answer


def test_agent_evaluation_report_is_labeled_deterministic():
    report = evaluate_agent()
    assert report["dataset"]["cases"] == 24
    assert report["metrics"]["tool_selection_accuracy"] == 1.0
    assert report["metrics"]["grounded_outcome_accuracy"] == 1.0
    assert "not an LLM" in render_markdown(report)
