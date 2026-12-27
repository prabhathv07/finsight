import json

import pytest

from evaluation.metrics import ndcg_at_k, recall_at_k, reciprocal_rank
from evaluation.retrieval import (
    Document,
    RetrievalIndex,
    reciprocal_rank_fusion,
    tokenize,
)
from evaluation.run_retrieval import evaluate_dataset, load_dataset, render_markdown


def _docs():
    return [
        Document(
            source_id="semis",
            run_date="2026-06-20",
            source="commentary",
            symbols=("SOXX", "NVDA"),
            text="Semiconductors and chip shares rallied on AI demand.",
        ),
        Document(
            source_id="energy",
            run_date="2026-06-19",
            source="commentary",
            symbols=("XLE", "CL=F"),
            text="Energy shares fell as crude oil inventories built.",
        ),
        Document(
            source_id="banks",
            run_date="2026-06-18",
            source="summary",
            symbols=("JPM", "XLF"),
            text="Banks rose as Treasury yields increased.",
        ),
    ]


def test_tokenize_preserves_market_symbols_and_expands_synonyms():
    tokens = tokenize("How did chips and ^VIX trade?", expand_synonyms=True)
    assert "chips" in tokens
    assert "semiconductors" in tokens
    assert "^vix" in tokens
    assert "vix" in tokens


@pytest.mark.parametrize("method", ["bm25", "tfidf", "hybrid", "hybrid_rerank"])
def test_each_retrieval_method_ranks_relevant_document(method):
    results = RetrievalIndex(_docs()).search(
        "semiconductor chip rally", method=method, top_k=2
    )
    assert results
    assert results[0].document.source_id == "semis"
    assert results[0].as_dict()["citation"] == "[semis]"


def test_zero_score_documents_are_not_returned_as_evidence():
    assert RetrievalIndex(_docs()).search("unrelated astrophysics", top_k=3) == []


def test_reciprocal_rank_fusion_rewards_consensus():
    fused = reciprocal_rank_fusion([["a", "b", "c"], ["b", "a", "d"]])
    assert fused[:2] == ["a", "b"]


def test_ranking_metrics():
    ranked = ["primary", "other", "supporting"]
    relevance = {"primary": 2, "supporting": 1}
    assert recall_at_k(ranked, relevance, 1) == 0.5
    assert recall_at_k(ranked, relevance, 3) == 1.0
    assert reciprocal_rank(ranked, relevance) == 1.0
    assert ndcg_at_k(ranked, relevance, 3) < 1.0
    assert ndcg_at_k(["primary", "supporting"], relevance, 2) == 1.0


def test_fixture_dataset_is_labeled_and_consistent():
    data = load_dataset()
    document_ids = {doc.source_id for doc in data["_documents"]}
    assert len(document_ids) == 36
    assert len(data["queries"]) == 28
    for query in data["queries"]:
        assert query["relevance"]
        assert set(query["relevance"]) <= document_ids
        assert max(query["relevance"].values()) == 2


def test_evaluation_report_contains_all_methods_and_limitations(tmp_path):
    report = evaluate_dataset(load_dataset(), repeats=1)
    assert set(report["methods"]) == {"bm25", "tfidf", "hybrid", "hybrid_rerank"}
    for result in report["methods"].values():
        assert result["status"] == "run"
        assert 0 <= result["metrics"]["recall_at_5"] <= 1
        assert 0 <= result["metrics"]["mrr"] <= 1
        assert result["latency"]["median_ms"] >= 0
    markdown = render_markdown(report)
    assert "not production" in markdown
    assert "not a neural semantic embedding model" in markdown
    # Machine-readable output must remain JSON serializable.
    json.dumps(report)
