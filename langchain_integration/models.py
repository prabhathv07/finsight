"""Structured output models for the optional LangChain integration."""

from __future__ import annotations

from pydantic import BaseModel, Field

from mcp_server.service import Citation


class StructuredAnswer(BaseModel):
    """A grounded answer with the evidence used to produce it."""

    question: str
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    evidence_count: int = 0
    data_mode: str = "sample"
    note: str = ""
