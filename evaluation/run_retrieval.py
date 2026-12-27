"""Run the reproducible offline FinSight retrieval evaluation.

Examples:
    python -m evaluation.run_retrieval
    python -m evaluation.run_retrieval --output-dir evaluation/results

The default dataset is a labeled sample fixture, not production briefing
history. The vector baseline is TF-IDF cosine over sparse term vectors; it is
not a neural embedding model and does not measure Gemini/pgvector quality.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from statistics import mean

from evaluation.metrics import (
    citation_proxy,
    ndcg_at_k,
    recall_at_k,
    reciprocal_rank,
    summarize_latency_ms,
)
from evaluation.retrieval import Document, Method, RetrievalIndex

DEFAULT_DATASET = Path(__file__).parent / "fixtures" / "retrieval_dataset.json"
DEFAULT_OUTPUT_DIR = Path(__file__).parent / "results"
METHODS: tuple[Method, ...] = ("bm25", "tfidf", "hybrid", "hybrid_rerank")
METHOD_LABELS = {
    "bm25": "BM25 lexical",
    "tfidf": "TF-IDF cosine vector (offline sparse baseline)",
    "hybrid": "Hybrid BM25 + TF-IDF (RRF)",
    "hybrid_rerank": "Hybrid RRF + feature reranker",
}


def load_dataset(path: Path = DEFAULT_DATASET) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    documents = [
        Document(
            source_id=item["source_id"],
            run_date=item["run_date"],
            source=item["source"],
            text=item["text"],
            symbols=tuple(item.get("symbols", [])),
            title=item.get("title", ""),
        )
        for item in data["documents"]
    ]
    data["_documents"] = documents
    return data


def evaluate_dataset(
    data: dict,
    *,
    methods: tuple[Method, ...] = METHODS,
    top_k: int = 5,
    repeats: int = 20,
) -> dict:
    documents: list[Document] = data["_documents"]
    documents_by_id = {doc.source_id: doc for doc in documents}
    index = RetrievalIndex(documents)
    method_results = {}

    for method in methods:
        per_query = []
        latencies_ms = []
        for query in data["queries"]:
            # Warm, repeated timing reduces one-off scheduler noise while the
            # ranking itself is deterministic and taken from the final run.
            results = []
            for _ in range(repeats):
                started = time.perf_counter()
                results = index.search(query["question"], method=method, top_k=top_k)
                latencies_ms.append((time.perf_counter() - started) * 1000.0)
            ranked_ids = [result.document.source_id for result in results]
            relevance = {key: int(value) for key, value in query["relevance"].items()}
            citation = citation_proxy(
                ranked_ids,
                relevance,
                documents_by_id,
                query.get("expected_terms", []),
                k=3,
            )
            per_query.append(
                {
                    "query_id": query["id"],
                    "question": query["question"],
                    "ranked_source_ids": ranked_ids,
                    "scores": [round(result.score, 6) for result in results],
                    "recall_at_1": recall_at_k(ranked_ids, relevance, 1),
                    "recall_at_3": recall_at_k(ranked_ids, relevance, 3),
                    "recall_at_5": recall_at_k(ranked_ids, relevance, 5),
                    "reciprocal_rank": reciprocal_rank(ranked_ids, relevance),
                    "ndcg_at_5": ndcg_at_k(ranked_ids, relevance, 5),
                    **citation,
                }
            )

        def avg(field: str, rows=per_query) -> float:
            return mean(row[field] for row in rows) if rows else 0.0

        method_results[method] = {
            "label": METHOD_LABELS[method],
            "status": "run",
            "metrics": {
                "recall_at_1": avg("recall_at_1"),
                "recall_at_3": avg("recall_at_3"),
                "recall_at_5": avg("recall_at_5"),
                "mrr": avg("reciprocal_rank"),
                "ndcg_at_5": avg("ndcg_at_5"),
                "top1_relevant_rate": avg("top1_relevant"),
                "relevant_citation_rate_at_3": avg("relevant_citation_rate"),
                "expected_term_coverage_at_3": avg("expected_term_coverage"),
            },
            "latency": summarize_latency_ms(latencies_ms),
            "per_query": per_query,
        }

    return {
        "dataset": {
            "name": data["name"],
            "description": data["description"],
            "documents": len(documents),
            "queries": len(data["queries"]),
            "relevance_grades": "2 = primary evidence, 1 = supporting evidence",
            "production_data": False,
        },
        "configuration": {
            "top_k": top_k,
            "latency_repeats_per_query": repeats,
            "methods": list(methods),
            "vector_method": "TF-IDF cosine over sparse term vectors (offline; not neural embeddings)",
            "hybrid_method": "Reciprocal-rank fusion, k=60",
            "reranker": "Transparent features: query coverage, exact phrase, symbol/date match, source-type bonus",
        },
        "methods": method_results,
        "limitations": [
            "Sample fixture corpus, not production briefing history.",
            "TF-IDF is a sparse offline vector baseline; it does not estimate Gemini embedding or pgvector quality.",
            "Citation metrics are proxies based on labeled relevance and expected terms, not human judgments of generated answers.",
            "Latency is local in-memory search over the fixture corpus and excludes network, database, embedding, and LLM time.",
            "The fixture is small enough for regression testing, not for claiming production retrieval quality.",
        ],
    }


def render_markdown(report: dict) -> str:
    dataset = report["dataset"]
    lines = [
        "# FinSight offline retrieval evaluation",
        "",
        (
            f"Dataset: `{dataset['name']}` — {dataset['documents']} sample briefing chunks, "
            f"{dataset['queries']} labeled queries."
        ),
        "",
        (
            "This is a reproducible offline fixture evaluation. It is **not** production "
            "briefing history and does **not** measure Gemini embeddings or pgvector."
        ),
        "",
        "| Method | Recall@1 | Recall@3 | Recall@5 | MRR | nDCG@5 | Top-1 relevant | Relevant citations@3 | Expected terms@3 | Median latency | p95 latency |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for result in report["methods"].values():
        metrics = result["metrics"]
        latency = result["latency"]
        lines.append(
            "| {label} | {r1:.3f} | {r3:.3f} | {r5:.3f} | {mrr:.3f} | {ndcg:.3f} | "
            "{top1:.3f} | {cite:.3f} | {terms:.3f} | {median:.3f} ms | {p95:.3f} ms |".format(
                label=result["label"],
                r1=metrics["recall_at_1"],
                r3=metrics["recall_at_3"],
                r5=metrics["recall_at_5"],
                mrr=metrics["mrr"],
                ndcg=metrics["ndcg_at_5"],
                top1=metrics["top1_relevant_rate"],
                cite=metrics["relevant_citation_rate_at_3"],
                terms=metrics["expected_term_coverage_at_3"],
                median=latency["median_ms"],
                p95=latency["p95_ms"],
            )
        )
    lines.extend(
        [
            "",
            "## Method notes",
            "",
            "- **BM25:** lexical ranking with a small explicit finance synonym expansion.",
            "- **TF-IDF cosine:** sparse offline vector baseline; not a neural semantic embedding model.",
            "- **Hybrid:** reciprocal-rank fusion (k=60) of BM25 and TF-IDF rankings.",
            "- **Reranked hybrid:** RRF plus inspectable exact-phrase, term-coverage, symbol/date, and source-type features.",
            "- **Citation proxy:** labeled relevance of the top three sources plus expected-term coverage. It is not a human groundedness judgment.",
            "",
            "## Limitations",
            "",
        ]
    )
    lines.extend(f"- {item}" for item in report["limitations"])
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--repeats", type=int, default=20)
    args = parser.parse_args(argv)

    data = load_dataset(args.dataset)
    report = evaluate_dataset(data, top_k=args.top_k, repeats=args.repeats)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.output_dir / "retrieval-eval.json"
    markdown_path = args.output_dir / "retrieval-eval.md"
    json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    markdown_path.write_text(render_markdown(report), encoding="utf-8")

    print(f"Wrote {json_path}")
    print(f"Wrote {markdown_path}")
    for method, result in report["methods"].items():
        metrics = result["metrics"]
        print(
            f"{method}: Recall@5={metrics['recall_at_5']:.3f} "
            f"MRR={metrics['mrr']:.3f} nDCG@5={metrics['ndcg_at_5']:.3f} "
            f"median={result['latency']['median_ms']:.3f}ms"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
