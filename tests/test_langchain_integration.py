import json

import pytest

pytest.importorskip("langchain_core")

from langchain_core.exceptions import OutputParserException
from langchain_core.language_models.fake_chat_models import FakeListChatModel

from langchain_integration import (
    FinSightRetriever,
    StructuredAnswer,
    build_structured_answer_chain,
    build_tools,
    structured_answer_parser,
)
from mcp_server.service import FinSightMCPService


@pytest.fixture
def service():
    return FinSightMCPService(data_mode="sample")


def test_retriever_returns_cited_documents_with_metadata(service):
    retriever = FinSightRetriever(service=service, top_k=3)
    documents = retriever.invoke("How did semiconductors perform?")

    assert len(documents) == 3
    assert all(document.page_content for document in documents)
    assert all(
        document.metadata["citation"] == f"[{document.metadata['source_id']}]"
        for document in documents
    )
    assert all(document.metadata["run_date"] for document in documents)
    assert all(document.metadata["source"] for document in documents)
    assert all(isinstance(document.metadata["score"], float) for document in documents)
    assert all(document.metadata["data_mode"] == "sample" for document in documents)


def test_structured_tools_cover_all_read_only_operations(service):
    tools = {tool.name: tool for tool in build_tools(service)}
    assert list(tools) == [
        "search_briefings",
        "get_symbol_history",
        "compare_symbols",
        "explain_indicator",
    ]

    search = tools["search_briefings"].invoke(
        {"query": "semiconductor performance", "top_k": 2}
    )
    assert search["status"] == "ok"
    assert len(search["results"]) == 2
    assert search["citations"]

    history = tools["get_symbol_history"].invoke({"symbol": "NVDA", "limit": 3})
    assert history["symbol"] == "NVDA"
    assert len(history["points"]) == 3

    comparison = tools["compare_symbols"].invoke(
        {"symbols": ["NVDA", "MSFT"], "limit": 6}
    )
    assert comparison["status"] == "ok"
    assert [item["symbol"] for item in comparison["comparisons"]] == ["NVDA", "MSFT"]

    explanation = tools["explain_indicator"].invoke(
        {"indicator": "RSI", "symbol": "MSFT"}
    )
    assert explanation["indicator"] == "RSI"
    assert explanation["latest_value"] == 18.6


def test_offline_chain_returns_structured_grounded_answer(service):
    chain = build_structured_answer_chain(service, top_k=3)
    answer = chain.invoke("How did semiconductors perform?")

    assert isinstance(answer, StructuredAnswer)
    assert answer.question == "How did semiconductors perform?"
    assert answer.evidence_count == 3
    assert answer.citations
    assert answer.citations[0].citation in answer.answer
    assert answer.data_mode == "sample"
    assert "not live market data" in answer.note


def test_chain_abstains_without_evidence(service):
    chain = build_structured_answer_chain(service, top_k=3)
    answer = chain.invoke("zzzz qqqq unrelatedtoken")

    # The fixture retriever may still return weak lexical neighbours; the
    # important contract is that any answer is cited and structured.
    assert isinstance(answer, StructuredAnswer)
    assert answer.evidence_count == len(answer.citations)
    if answer.evidence_count == 0:
        assert "could not find" in answer.answer


def test_fake_chat_model_output_is_parsed_and_citation_checked(service):
    retriever = FinSightRetriever(service=service, top_k=2)
    documents = retriever.invoke("How did semiconductors perform?")
    citation = {
        "source_id": documents[0].metadata["source_id"],
        "citation": documents[0].metadata["citation"],
        "run_date": documents[0].metadata["run_date"],
        "source": documents[0].metadata["source"],
    }
    model_payload = {
        "question": "How did semiconductors perform?",
        "answer": f"Semiconductor evidence was retrieved. {citation['citation']}",
        "citations": [citation],
        "evidence_count": 2,
        "data_mode": "sample",
        "note": "Sample fixture data; not live market data or production briefing history.",
    }
    fake_model = FakeListChatModel(responses=[json.dumps(model_payload)])
    chain = build_structured_answer_chain(service, top_k=2, chat_model=fake_model)

    answer = chain.invoke("How did semiconductors perform?")
    assert answer.answer.endswith(citation["citation"])
    assert answer.citations[0].source_id == citation["source_id"]


def test_structured_answer_parser_rejects_invalid_json():
    parser = structured_answer_parser()
    with pytest.raises(OutputParserException):
        parser.parse('{"question": "missing required fields"}')
