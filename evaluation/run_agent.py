"""Run labeled tool-selection evaluation for the deterministic agent router."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from statistics import mean

from evaluation.metrics import summarize_latency_ms
from mcp_server.agent import DeterministicAgent, extract_symbols
from mcp_server.service import FinSightMCPService

DEFAULT_DATASET = Path(__file__).parent / "fixtures" / "agent_dataset.json"
DEFAULT_OUTPUT_DIR = Path(__file__).parent / "results"


def evaluate_agent(dataset_path: Path = DEFAULT_DATASET) -> dict:
    data = json.loads(dataset_path.read_text(encoding="utf-8"))
    agent = DeterministicAgent(FinSightMCPService(data_mode="sample"))
    rows = []
    latencies = []
    for case in data["cases"]:
        started = time.perf_counter()
        response = agent.answer(case["question"])
        latencies.append((time.perf_counter() - started) * 1000.0)
        extracted = extract_symbols(case["question"])
        expected_symbols = case.get("expected_symbols", [])
        symbol_match = all(symbol in extracted for symbol in expected_symbols)
        citation_present = bool(response.citations)
        citation_in_answer = any(
            citation["citation"] in response.answer for citation in response.citations
        )
        rows.append(
            {
                "case_id": case["id"],
                "question": case["question"],
                "expected_tool": case["expected_tool"],
                "selected_tool": response.tool_call.tool,
                "tool_correct": response.tool_call.tool == case["expected_tool"],
                "expected_symbols": expected_symbols,
                "extracted_symbols": extracted,
                "symbol_match": symbol_match,
                "expected_grounded": case["expect_grounded"],
                "grounded": response.grounded,
                "grounded_match": response.grounded == case["expect_grounded"],
                "citation_present": citation_present,
                "citation_in_answer": citation_in_answer,
                "answer": response.answer,
                "citations": response.citations,
            }
        )

    def rate(field: str) -> float:
        return mean(1.0 if row[field] else 0.0 for row in rows) if rows else 0.0

    grounded_rows = [row for row in rows if row["expected_grounded"]]
    return {
        "dataset": {
            "name": data["name"],
            "description": data["description"],
            "cases": len(rows),
            "production_data": False,
        },
        "router": "deterministic rule-based router/mock (not an LLM)",
        "data_mode": "sample",
        "metrics": {
            "tool_selection_accuracy": rate("tool_correct"),
            "symbol_extraction_accuracy": rate("symbol_match"),
            "grounded_outcome_accuracy": rate("grounded_match"),
            "citation_present_rate_expected_grounded": (
                mean(1.0 if row["citation_present"] else 0.0 for row in grounded_rows)
                if grounded_rows
                else 0.0
            ),
            "citation_in_answer_rate_expected_grounded": (
                mean(1.0 if row["citation_in_answer"] else 0.0 for row in grounded_rows)
                if grounded_rows
                else 0.0
            ),
        },
        "latency": summarize_latency_ms(latencies),
        "cases": rows,
        "limitations": [
            "Deterministic router baseline, not an LLM tool-selection evaluation.",
            "Sample fixture data only; no production database or live market data.",
            "Grounded means the composer returned cited tool evidence or correctly abstained; it is not a human answer-quality judgment.",
            "Latency excludes network, database, embedding, and LLM time.",
        ],
    }


def render_markdown(report: dict) -> str:
    metrics = report["metrics"]
    latency = report["latency"]
    lines = [
        "# FinSight deterministic agent evaluation",
        "",
        f"Dataset: `{report['dataset']['name']}` — {report['dataset']['cases']} labeled cases.",
        "",
        "Router: deterministic rule-based baseline/mock. **This is not an LLM evaluation.**",
        "",
        "| Metric | Result |",
        "|---|---:|",
        f"| Tool-selection accuracy | {metrics['tool_selection_accuracy']:.3f} |",
        f"| Symbol-extraction accuracy | {metrics['symbol_extraction_accuracy']:.3f} |",
        f"| Grounded/abstention outcome accuracy | {metrics['grounded_outcome_accuracy']:.3f} |",
        (
            "| Citation present when grounding expected | "
            f"{metrics['citation_present_rate_expected_grounded']:.3f} |"
        ),
        (
            "| Citation included in answer when grounding expected | "
            f"{metrics['citation_in_answer_rate_expected_grounded']:.3f} |"
        ),
        f"| Median latency | {latency['median_ms']:.3f} ms |",
        f"| p95 latency | {latency['p95_ms']:.3f} ms |",
        "",
        "## Limitations",
        "",
    ]
    lines.extend(f"- {item}" for item in report["limitations"])
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args(argv)
    report = evaluate_agent(args.dataset)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.output_dir / "agent-eval.json"
    markdown_path = args.output_dir / "agent-eval.md"
    json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    print(f"Wrote {json_path}")
    print(f"Wrote {markdown_path}")
    print(json.dumps(report["metrics"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
