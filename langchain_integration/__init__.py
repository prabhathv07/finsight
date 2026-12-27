"""Optional LangChain integration for FinSight's read-only tool service.

Importing this package requires ``langchain-core``. The production FastAPI
application does not import it, so the core deployment remains LangChain-free
unless this integration is explicitly installed and used.
"""

from langchain_integration.chain import (
    build_structured_answer_chain,
    structured_answer_parser,
    structured_answer_to_json,
)
from langchain_integration.models import StructuredAnswer
from langchain_integration.retriever import FinSightRetriever
from langchain_integration.tools import build_tools

__all__ = [
    "FinSightRetriever",
    "StructuredAnswer",
    "build_structured_answer_chain",
    "build_tools",
    "structured_answer_parser",
    "structured_answer_to_json",
]
