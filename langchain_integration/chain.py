"""Structured-answer LangChain runnable over FinSight retrieval.

Without a chat model, the chain is a deterministic extractive composer: it
returns the strongest retrieved excerpts with citations and abstains when no
evidence is found. With a chat model, the same retrieved context is passed
through a prompt and parsed into the same Pydantic model. The default path is
offline and is what the tests exercise; it does not call Gemini or any other
provider.
"""

from __future__ import annotations

import json
from typing import Any

from langchain_core.documents import Document
from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import Runnable, RunnableLambda

from langchain_integration.models import StructuredAnswer
from langchain_integration.retriever import FinSightRetriever
from mcp_server.service import Citation, FinSightMCPService


def structured_answer_parser() -> PydanticOutputParser:
    """Return the parser used for model-produced structured answers."""

    return PydanticOutputParser(pydantic_object=StructuredAnswer)


def _question_from_input(value: str | dict[str, Any]) -> str:
    if isinstance(value, str):
        return value
    question = value.get("question") or value.get("query")
    if not isinstance(question, str) or not question.strip():
        raise ValueError("chain input must be a question string or {'question': ...}")
    return question


def _citations(documents: list[Document]) -> list[Citation]:
    return [
        Citation(
            source_id=str(document.metadata["source_id"]),
            citation=str(document.metadata["citation"]),
            run_date=document.metadata.get("run_date"),
            source=document.metadata.get("source"),
        )
        for document in documents
    ]


def _extractive_answer(question: str, documents: list[Document]) -> StructuredAnswer:
    if not documents:
        return StructuredAnswer(
            question=question,
            answer="I could not find relevant FinSight briefing evidence for that question.",
            citations=[],
            evidence_count=0,
            data_mode="sample",
            note="No retrieved evidence; the chain abstained instead of fabricating an answer.",
        )

    excerpts = []
    for document in documents[:3]:
        citation = document.metadata["citation"]
        excerpts.append(f"{document.page_content.strip()} {citation}")
    first = documents[0].metadata
    return StructuredAnswer(
        question=question,
        answer=" ".join(excerpts),
        citations=_citations(documents),
        evidence_count=len(documents),
        data_mode=str(first.get("data_mode", "sample")),
        note=str(first.get("note", "")),
    )


def _context(documents: list[Document]) -> str:
    return "\n\n".join(
        (
            f"Citation: {document.metadata['citation']}\n"
            f"Run date: {document.metadata.get('run_date')}\n"
            f"Source: {document.metadata.get('source')}\n"
            f"Excerpt: {document.page_content}"
        )
        for document in documents
    )


def build_structured_answer_chain(
    service: FinSightMCPService,
    *,
    top_k: int = 5,
    chat_model: Any | None = None,
) -> Runnable:
    """Build a runnable returning :class:`StructuredAnswer`.

    ``chat_model`` is optional. When supplied, it must be a LangChain chat
    model runnable; its output is parsed and validated as StructuredAnswer.
    When omitted, no model or network call is made.
    """

    retriever = FinSightRetriever(service=service, top_k=top_k)

    def retrieve(value: str | dict[str, Any]) -> dict[str, Any]:
        question = _question_from_input(value)
        documents = retriever.invoke(question)
        return {"question": question, "documents": documents}

    if chat_model is None:
        return RunnableLambda(retrieve) | RunnableLambda(
            lambda payload: _extractive_answer(payload["question"], payload["documents"])
        )

    parser = structured_answer_parser()
    prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                (
                    "Answer only from the supplied FinSight excerpts. Preserve citations. "
                    "If the excerpts do not support an answer, say so in the answer field. "
                    "Return only JSON matching these instructions:\n{format_instructions}"
                ),
            ),
            ("human", "Question: {question}\n\nExcerpts:\n{context}"),
        ]
    ).partial(format_instructions=parser.get_format_instructions())

    def prompt_input(payload: dict[str, Any]) -> dict[str, str]:
        return {
            "question": payload["question"],
            "context": _context(payload["documents"]),
        }

    def validate(payload: dict[str, Any]) -> StructuredAnswer:
        # The parser validates shape; this check prevents a model from
        # returning citations that were not in the retrieved evidence.
        parsed = payload["parsed"]
        allowed = {citation.citation for citation in _citations(payload["documents"])}
        returned = {citation.citation for citation in parsed.citations}
        if not returned.issubset(allowed):
            raise ValueError("structured answer contains citations outside retrieved evidence")
        return parsed

    return (
        RunnableLambda(retrieve)
        | RunnableLambda(
            lambda payload: {
                **payload,
                "parsed": (RunnableLambda(prompt_input) | prompt | chat_model | parser).invoke(
                    payload
                ),
            }
        )
        | RunnableLambda(validate)
    )


def structured_answer_to_json(answer: StructuredAnswer) -> str:
    """Serialize a structured answer for CLI/demo output."""

    return json.dumps(answer.model_dump(mode="json"), indent=2)
