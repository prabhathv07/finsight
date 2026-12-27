"""Offline sample-mode demo for the LangChain structured-answer chain."""

from __future__ import annotations

import argparse

from langchain_integration.chain import (
    build_structured_answer_chain,
    structured_answer_to_json,
)
from mcp_server.service import FinSightMCPService


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "question",
        nargs="?",
        default="How did semiconductors perform?",
        help="Question to run against sample briefing fixtures",
    )
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args()

    service = FinSightMCPService(data_mode="sample")
    chain = build_structured_answer_chain(service, top_k=args.top_k)
    print(structured_answer_to_json(chain.invoke(args.question)))


if __name__ == "__main__":
    main()
