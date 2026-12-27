"""Ranking and citation-proxy metrics for labeled retrieval evaluation."""

from __future__ import annotations

import math
from statistics import mean, median


def recall_at_k(ranked_ids: list[str], relevance: dict[str, int], k: int) -> float:
    relevant = {source_id for source_id, grade in relevance.items() if grade > 0}
    if not relevant:
        return 0.0
    return len(relevant & set(ranked_ids[:k])) / len(relevant)


def reciprocal_rank(ranked_ids: list[str], relevance: dict[str, int]) -> float:
    for rank, source_id in enumerate(ranked_ids, start=1):
        if relevance.get(source_id, 0) > 0:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(ranked_ids: list[str], relevance: dict[str, int], k: int) -> float:
    dcg = 0.0
    for rank, source_id in enumerate(ranked_ids[:k], start=1):
        grade = relevance.get(source_id, 0)
        if grade:
            dcg += (2**grade - 1) / math.log2(rank + 1)
    ideal_grades = sorted(relevance.values(), reverse=True)[:k]
    ideal = sum(
        (2**grade - 1) / math.log2(rank + 1)
        for rank, grade in enumerate(ideal_grades, start=1)
        if grade
    )
    return dcg / ideal if ideal else 0.0


def citation_proxy(
    ranked_ids: list[str],
    relevance: dict[str, int],
    documents_by_id: dict,
    expected_terms: list[str],
    *,
    k: int = 3,
) -> dict:
    """Check whether top citations are relevant and contain expected evidence.

    This is a groundedness proxy, not a substitute for human or LLM judging of
    a generated answer. It verifies that the sources an answer would cite are
    labeled relevant and contain the key terms/numbers for the question.
    """

    top_ids = ranked_ids[:k]
    if not top_ids:
        return {
            "top1_relevant": 0.0,
            "relevant_citation_rate": 0.0,
            "expected_term_coverage": 0.0,
        }
    relevant_rate = mean(1.0 if relevance.get(source_id, 0) > 0 else 0.0 for source_id in top_ids)
    cited_text = "\n".join(documents_by_id[source_id].text for source_id in top_ids).lower()
    term_coverage = (
        mean(1.0 if term.lower() in cited_text else 0.0 for term in expected_terms)
        if expected_terms
        else 1.0
    )
    return {
        "top1_relevant": 1.0 if relevance.get(top_ids[0], 0) > 0 else 0.0,
        "relevant_citation_rate": relevant_rate,
        "expected_term_coverage": term_coverage,
    }


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * pct
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[int(position)]
    return ordered[lower] * (upper - position) + ordered[upper] * (position - lower)


def summarize_latency_ms(values: list[float]) -> dict:
    return {
        "mean_ms": mean(values) if values else 0.0,
        "median_ms": median(values) if values else 0.0,
        "p95_ms": percentile(values, 0.95),
        "min_ms": min(values) if values else 0.0,
        "max_ms": max(values) if values else 0.0,
    }
