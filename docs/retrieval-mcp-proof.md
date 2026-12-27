# FinSight retrieval evaluation and read-only MCP proof

This branch adds two isolated proof layers without changing the production
briefing pipeline, Render deployment, or token-gated `POST /ask` endpoint:

1. A reproducible offline retrieval evaluation comparing BM25, TF-IDF cosine,
   hybrid reciprocal-rank fusion, and a reranked hybrid.
2. A read-only MCP server whose briefing search uses the evaluated reranked
   hybrid method, plus deterministic agent/tool-selection evaluation.

## What is production, sample, and offline

| Area | Status |
|---|---|
| Existing briefing pipeline and `POST /ask` | Production behavior unchanged; Gemini embeddings, pgvector on Postgres, token gate retained |
| Retrieval fixture | 36 labeled sample briefing chunks and 28 labeled queries; not production history |
| Vector baseline | TF-IDF cosine over sparse term vectors; not a neural embedding model |
| MCP default mode | Deterministic sample briefings and sample market history; no database or secret |
| MCP database mode | Explicit opt-in; read-only SELECT queries against configured FinSight tables |
| Agent router | Deterministic rule-based baseline/mock; not an LLM evaluation |

The 2026-06-20 fixture facts are derived from labels already present in
`eval_rag.py`. Other fixture chunks are sample distractors created for
regression evaluation and must not be cited as live market data.

## Retrieval evaluation

Run:

```bash
python -m evaluation.run_retrieval
```

Outputs:

- `evaluation/results/retrieval-eval.json`
- `evaluation/results/retrieval-eval.md`

Current fixture result:

| Method | Recall@1 | Recall@3 | Recall@5 | MRR | nDCG@5 | Top-1 relevant | Expected terms@3 |
|---|---:|---:|---:|---:|---:|---:|---:|
| BM25 lexical | 0.613 | 0.929 | 0.982 | 0.902 | 0.854 | 0.821 | 0.929 |
| TF-IDF cosine vector | 0.613 | 0.929 | 0.982 | 0.896 | 0.853 | 0.821 | 0.929 |
| Hybrid BM25 + TF-IDF (RRF) | 0.613 | 0.929 | 0.982 | 0.902 | 0.858 | 0.821 | 0.929 |
| Hybrid RRF + feature reranker | 0.720 | 0.952 | 1.000 | 0.964 | 0.914 | 0.929 | 0.964 |

Latency in the generated report is local in-memory fixture search only. It
excludes database, network, embedding, and LLM time.

### Methods

- **BM25:** lexical ranking with a small explicit finance synonym expansion.
- **TF-IDF cosine:** sparse offline vector baseline. It is useful for a
  reproducible comparison, but it does not estimate Gemini embedding quality.
- **Hybrid:** reciprocal-rank fusion with `k=60`.
- **Reranker:** transparent features for query-term coverage, exact phrase,
  symbol/date matches, and summary-versus-commentary source type. Documents
  found by neither base retriever cannot be promoted by reranker features.
- **Citation proxy:** labeled relevance of the top three sources and
  expected-term coverage. This is not a human groundedness judgment.

## MCP server

Install the optional dependency set and run the stdio server in sample mode:

```bash
pip install -r requirements-mcp.txt
python -m mcp_server.server
```

Database mode is explicit and read-only:

```bash
FINSIGHT_MCP_DATA_MODE=database python -m mcp_server.server
```

Database mode uses the existing `DATABASE_URL` configuration and only issues
SELECT queries. It searches at most the 5,000 most recent briefing chunks in
memory with the evaluated hybrid method; it does not call Gemini or write to
the database. Do not expose database mode publicly without an authenticated
transport and deployment review. The implemented transport is local stdio.

### Tools

| Tool | Purpose | Bounds |
|---|---|---|
| `search_briefings` | Cited briefing-chunk search with optional date/symbol filters | Query 3-500 chars, `top_k` 1-10, at most 10 symbols |
| `get_symbol_history` | Stored price and indicator points for one symbol | Validated symbol, limit 1-60 |
| `compare_symbols` | Latest price, window return, RSI, MA20, price vs MA20 | 2-5 unique symbols, limit 1-60 |
| `explain_indicator` | RSI/MA9/MA20/MA50 definition and optional latest symbol value | Fixed indicator allowlist |

All tools declare MCP read-only, non-destructive, idempotent, closed-world
annotations. Results are structured Pydantic models with stable source IDs
and citations. Validation failures return safe MCP tool errors. Logging
records tool name, duration, data mode, query length, and result count; it
does not log query text or secrets.

## Deterministic agent evaluation

Run:

```bash
python -m evaluation.run_agent
```

Outputs:

- `evaluation/results/agent-eval.json`
- `evaluation/results/agent-eval.md`

Current result on 24 labeled sample cases:

| Metric | Result |
|---|---:|
| Tool-selection accuracy | 1.000 |
| Symbol-extraction accuracy | 1.000 |
| Grounded/abstention outcome accuracy | 1.000 |
| Citation present when grounding expected | 1.000 |
| Citation included in answer when grounding expected | 1.000 |

This evaluates a deterministic rule-based router and citation-preserving
composer. It does not claim LLM tool-selection quality. A future LLM router
should be environment-gated and measured on the same cases before replacing
the deterministic baseline.

## Architecture

```text
evaluation/fixtures/retrieval_dataset.json
        |
        v
evaluation/retrieval.py
  BM25 + TF-IDF -> RRF -> feature reranker
        |                         |
        v                         v
evaluation/run_retrieval.py   mcp_server/service.py
  metrics + JSON/Markdown       sample data or read-only DB SELECTs
                                      |
                                      v
                              mcp_server/server.py
                                MCP SDK v2 stdio tools
                                      ^
                                      |
                              mcp_server/agent.py
                                deterministic router/composer
                                      |
                                      v
                              evaluation/run_agent.py
```

## Limitations and next steps

- Replace or augment the sample fixture with a larger labeled set from real
  briefing history before making production retrieval-quality claims.
- Evaluate Gemini/pgvector retrieval separately with an approved key and a
  non-production or read-only corpus snapshot.
- Add human or carefully validated LLM judgments for answer groundedness;
  current citation metrics are proxies.
- Add an authenticated Streamable HTTP deployment only after a security
  review; local stdio is the supported transport in this proof.
- Evaluate an LLM router on the same agent cases before claiming agent
  tool-selection quality beyond the deterministic baseline.
- Consider integrating hybrid retrieval into production `/ask` only after
  real-corpus evaluation, threshold calibration, and a separate deployment
  decision. This branch does not make that change.
