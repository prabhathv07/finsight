"""Deterministic retrieval methods used by the offline proof and MCP layer.

The production ``/ask`` path still uses Gemini embeddings and pgvector. This
module deliberately does not call a model API. It provides four comparable,
fully offline methods over briefing-chunk text:

* BM25 lexical retrieval
* TF-IDF cosine vector retrieval (a sparse offline vector baseline, not a
  neural semantic embedding model)
* hybrid reciprocal-rank fusion (RRF) of BM25 and TF-IDF
* hybrid retrieval plus a transparent feature reranker

Keeping these methods dependency-free makes the evaluation reproducible in CI
and lets the read-only MCP server search stored chunk text without spending
embedding quota or weakening the existing token-gated ``/ask`` endpoint.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

Method = Literal["bm25", "tfidf", "hybrid", "hybrid_rerank"]

_TOKEN_RE = re.compile(r"\^[a-z]{1,6}|[a-z]{1,6}=f|[a-z0-9]+(?:[./-][a-z0-9]+)*", re.IGNORECASE)
_STOPWORDS = {
    "a",
    "about",
    "briefing",
    "briefings",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "did",
    "do",
    "does",
    "for",
    "from",
    "how",
    "in",
    "into",
    "is",
    "it",
    "of",
    "on",
    "or",
    "please",
    "say",
    "show",
    "tell",
    "that",
    "the",
    "this",
    "to",
    "was",
    "were",
    "what",
    "when",
    "which",
    "with",
}

# Small, explicit finance vocabulary bridge for the offline baseline. This is
# not presented as learned semantics; it is a deterministic synonym expansion
# that helps lexical/sparse methods handle common briefing paraphrases.
_SYNONYMS = {
    "chip": {"semiconductor", "semiconductors", "soxx"},
    "chips": {"semiconductor", "semiconductors", "soxx"},
    "semiconductor": {"chip", "chips", "soxx"},
    "semiconductors": {"chip", "chips", "soxx"},
    "volatility": {"vix"},
    "fear": {"vix", "volatility"},
    "rates": {"yield", "yields", "tnx", "treasury"},
    "yield": {"rates", "tnx", "treasury"},
    "yields": {"rates", "tnx", "treasury"},
    "oil": {"crude", "cl=f", "energy"},
    "crude": {"oil", "cl=f", "energy"},
    "gold": {"gc=f"},
    "futures": {"es=f", "nq=f", "ym=f", "rty=f"},
    "oversold": {"rsi"},
    "overbought": {"rsi"},
    "momentum": {"rsi"},
    "banks": {"financials", "xlf", "jpm", "bac", "gs"},
    "financials": {"banks", "xlf"},
    "healthcare": {"health", "xlv"},
    "health": {"healthcare", "xlv"},
    "utilities": {"xlu"},
    "materials": {"xlb"},
    "industrials": {"xli"},
    "staples": {"xlp"},
    "discretionary": {"xly"},
    "communication": {"xlc"},
    "real": {"estate", "xlre"},
    "estate": {"real", "xlre"},
}


def tokenize(text: str, *, expand_synonyms: bool = False) -> list[str]:
    """Tokenize text while preserving tickers and common market symbols."""

    tokens = []
    for raw in _TOKEN_RE.findall(text or ""):
        token = raw.lower().strip("./-")
        if not token or token in _STOPWORDS:
            continue
        tokens.append(token)
        # Index both SOXX and the full ^VIX / ES=F forms in a normalized way.
        if token.startswith("^"):
            tokens.append(token[1:])
        if "=" in token:
            tokens.append(token.split("=", 1)[0])
        if expand_synonyms:
            tokens.extend(sorted(_SYNONYMS.get(token, ())))
    return tokens


@dataclass(frozen=True)
class Document:
    """One retrievable briefing chunk with a stable citation identifier."""

    source_id: str
    run_date: str
    source: str
    text: str
    symbols: tuple[str, ...] = ()
    title: str = ""
    metadata: dict = field(default_factory=dict)

    @property
    def searchable_text(self) -> str:
        symbol_text = " ".join(self.symbols)
        return " ".join(
            part
            for part in (self.title, self.run_date, self.source, symbol_text, self.text)
            if part
        )


@dataclass(frozen=True)
class SearchResult:
    document: Document
    score: float
    rank: int
    method: Method
    component_scores: dict[str, float] = field(default_factory=dict)

    def as_dict(self, *, excerpt_chars: int = 360) -> dict:
        doc = self.document
        excerpt = doc.text.strip()
        if len(excerpt) > excerpt_chars:
            excerpt = excerpt[:excerpt_chars].rstrip() + "..."
        return {
            "source_id": doc.source_id,
            "run_date": doc.run_date,
            "source": doc.source,
            "symbols": list(doc.symbols),
            "score": round(float(self.score), 6),
            "rank": self.rank,
            "method": self.method,
            "component_scores": {
                key: round(float(value), 6)
                for key, value in self.component_scores.items()
            },
            "excerpt": excerpt,
            "citation": f"[{doc.source_id}]",
        }


class RetrievalIndex:
    """In-memory BM25/TF-IDF index over a bounded set of briefing chunks."""

    def __init__(self, documents: Iterable[Document]):
        self.documents = list(documents)
        if len({doc.source_id for doc in self.documents}) != len(self.documents):
            raise ValueError("document source_id values must be unique")

        self._tokens = [tokenize(doc.searchable_text) for doc in self.documents]
        self._term_freqs = [Counter(tokens) for tokens in self._tokens]
        self._doc_lengths = [len(tokens) for tokens in self._tokens]
        self._avg_doc_length = (
            sum(self._doc_lengths) / len(self._doc_lengths) if self._doc_lengths else 0.0
        )

        document_frequency: Counter[str] = Counter()
        for term_freq in self._term_freqs:
            document_frequency.update(term_freq.keys())
        total = len(self.documents)
        self._idf = {
            term: math.log(1.0 + (total - freq + 0.5) / (freq + 0.5)) + 1.0
            for term, freq in document_frequency.items()
        }
        self._tfidf_vectors = [self._tfidf_vector(freq) for freq in self._term_freqs]
        self._tfidf_norms = [
            math.sqrt(sum(value * value for value in vector.values()))
            for vector in self._tfidf_vectors
        ]

    def _tfidf_vector(self, term_freq: Counter[str]) -> dict[str, float]:
        vector = {}
        for term, count in term_freq.items():
            # Sublinear TF dampens repeated summary symbols without hiding them.
            vector[term] = (1.0 + math.log(count)) * self._idf.get(term, 1.0)
        return vector

    def _bm25_scores(self, query: str) -> list[float]:
        query_terms = tokenize(query, expand_synonyms=True)
        if not query_terms or not self.documents:
            return [0.0] * len(self.documents)
        k1 = 1.5
        b = 0.75
        scores = []
        for idx, term_freq in enumerate(self._term_freqs):
            length_norm = 1.0 - b + b * (
                self._doc_lengths[idx] / self._avg_doc_length
                if self._avg_doc_length
                else 1.0
            )
            score = 0.0
            for term in query_terms:
                freq = term_freq.get(term, 0)
                if not freq:
                    continue
                score += self._idf.get(term, 1.0) * (
                    freq * (k1 + 1.0) / (freq + k1 * length_norm)
                )
            scores.append(score)
        return scores

    def _tfidf_scores(self, query: str) -> list[float]:
        query_freq = Counter(tokenize(query, expand_synonyms=True))
        if not query_freq or not self.documents:
            return [0.0] * len(self.documents)
        query_vector = self._tfidf_vector(query_freq)
        query_norm = math.sqrt(sum(value * value for value in query_vector.values()))
        if query_norm == 0:
            return [0.0] * len(self.documents)
        scores = []
        for vector, norm in zip(self._tfidf_vectors, self._tfidf_norms):
            if norm == 0:
                scores.append(0.0)
                continue
            dot = sum(value * vector.get(term, 0.0) for term, value in query_vector.items())
            scores.append(dot / (query_norm * norm))
        return scores

    @staticmethod
    def _ranked_indices(scores: list[float]) -> list[int]:
        return sorted(range(len(scores)), key=lambda idx: (-scores[idx], idx))

    def _hybrid_scores(
        self, bm25_scores: list[float], tfidf_scores: list[float]
    ) -> list[float]:
        """Reciprocal-rank fusion with the standard k=60 constant."""

        fused = [0.0] * len(self.documents)
        for scores in (bm25_scores, tfidf_scores):
            for rank, idx in enumerate(self._ranked_indices(scores), start=1):
                if scores[idx] > 0:
                    fused[idx] += 1.0 / (60.0 + rank)
        return fused

    def _rerank_scores(
        self,
        query: str,
        hybrid_scores: list[float],
        bm25_scores: list[float],
        tfidf_scores: list[float],
    ) -> list[float]:
        """Transparent feature reranker over the hybrid candidate ranking.

        Features are intentionally inspectable: exact phrase, query-term
        coverage, explicit symbol/date matches, and a small preference for
        commentary over the dense structured summary when the question is
        narrative rather than numeric. The base RRF score remains dominant.
        """

        query_lower = " ".join((query or "").lower().split())
        query_terms = set(tokenize(query))
        expanded_terms = set(tokenize(query, expand_synonyms=True))
        max_hybrid = max(hybrid_scores, default=0.0) or 1.0
        numeric_query = bool(
            re.search(r"\b(rsi|ma9|ma20|ma50|price|percent|%|yield|vix)\b", query_lower)
        )
        scores = []
        for idx, doc in enumerate(self.documents):
            if hybrid_scores[idx] <= 0:
                # Reranking features must never manufacture evidence for a
                # document neither base retriever found relevant.
                scores.append(0.0)
                continue
            doc_terms = set(self._term_freqs[idx])
            coverage = (
                len(expanded_terms & doc_terms) / len(expanded_terms)
                if expanded_terms
                else 0.0
            )
            exact_phrase = 1.0 if query_lower and query_lower in doc.text.lower() else 0.0
            symbol_match = 1.0 if query_terms & {s.lower() for s in doc.symbols} else 0.0
            date_match = 1.0 if doc.run_date in query_lower else 0.0
            source_bonus = 0.0
            if numeric_query and doc.source == "summary" or not numeric_query and doc.source == "commentary":
                source_bonus = 0.03

            # Normalize RRF to roughly [0, 1], then add bounded features.
            score = hybrid_scores[idx] / max_hybrid
            score += 0.18 * coverage
            score += 0.12 * exact_phrase
            score += 0.10 * symbol_match
            score += 0.08 * date_match
            score += source_bonus
            # Tiny tie-breakers preserve component evidence without dominating.
            score += 0.001 * min(bm25_scores[idx], 10.0)
            score += 0.001 * tfidf_scores[idx]
            scores.append(score)
        return scores

    def search(
        self,
        query: str,
        *,
        method: Method = "hybrid_rerank",
        top_k: int = 5,
        candidate_k: int | None = None,
    ) -> list[SearchResult]:
        if top_k < 1:
            raise ValueError("top_k must be at least 1")
        if not self.documents or not (query or "").strip():
            return []

        bm25_scores = self._bm25_scores(query)
        tfidf_scores = self._tfidf_scores(query)
        hybrid_scores = self._hybrid_scores(bm25_scores, tfidf_scores)

        if method == "bm25":
            final_scores = bm25_scores
        elif method == "tfidf":
            final_scores = tfidf_scores
        elif method == "hybrid":
            final_scores = hybrid_scores
        elif method == "hybrid_rerank":
            final_scores = self._rerank_scores(
                query, hybrid_scores, bm25_scores, tfidf_scores
            )
        else:  # pragma: no cover - Literal protects callers, runtime guard for CLI data
            raise ValueError(f"unknown retrieval method: {method}")

        ranked = self._ranked_indices(final_scores)
        if candidate_k is not None:
            ranked = ranked[:candidate_k]
        # Zero-score documents are not evidence. Returning them would make
        # citation/groundedness metrics look better than the retrieval is.
        ranked = [idx for idx in ranked if final_scores[idx] > 0][:top_k]
        return [
            SearchResult(
                document=self.documents[idx],
                score=final_scores[idx],
                rank=rank,
                method=method,
                component_scores={
                    "bm25": bm25_scores[idx],
                    "tfidf": tfidf_scores[idx],
                    "hybrid_rrf": hybrid_scores[idx],
                },
            )
            for rank, idx in enumerate(ranked, start=1)
        ]


def reciprocal_rank_fusion(rankings: Iterable[Iterable[str]], *, k: int = 60) -> list[str]:
    """Fuse ranked source-id lists; exposed for tests and future retrievers."""

    scores: defaultdict[str, float] = defaultdict(float)
    first_seen: dict[str, int] = {}
    for ranking in rankings:
        for rank, source_id in enumerate(ranking, start=1):
            scores[source_id] += 1.0 / (k + rank)
            first_seen.setdefault(source_id, len(first_seen))
    return sorted(scores, key=lambda source_id: (-scores[source_id], first_seen[source_id]))
