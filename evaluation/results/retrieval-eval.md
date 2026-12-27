# FinSight offline retrieval evaluation

Dataset: `finsight-offline-retrieval-fixture-v1` — 36 sample briefing chunks, 28 labeled queries.

This is a reproducible offline fixture evaluation. It is **not** production briefing history and does **not** measure Gemini embeddings or pgvector.

| Method | Recall@1 | Recall@3 | Recall@5 | MRR | nDCG@5 | Top-1 relevant | Relevant citations@3 | Expected terms@3 | Median latency | p95 latency |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| BM25 lexical | 0.613 | 0.929 | 0.982 | 0.902 | 0.854 | 0.821 | 0.565 | 0.929 | 0.110 ms | 0.177 ms |
| TF-IDF cosine vector (offline sparse baseline) | 0.613 | 0.929 | 0.982 | 0.896 | 0.853 | 0.821 | 0.565 | 0.929 | 0.108 ms | 0.178 ms |
| Hybrid BM25 + TF-IDF (RRF) | 0.613 | 0.929 | 0.982 | 0.902 | 0.858 | 0.821 | 0.565 | 0.929 | 0.110 ms | 0.177 ms |
| Hybrid RRF + feature reranker | 0.720 | 0.952 | 1.000 | 0.964 | 0.914 | 0.929 | 0.565 | 0.964 | 0.144 ms | 0.238 ms |

## Method notes

- **BM25:** lexical ranking with a small explicit finance synonym expansion.
- **TF-IDF cosine:** sparse offline vector baseline; not a neural semantic embedding model.
- **Hybrid:** reciprocal-rank fusion (k=60) of BM25 and TF-IDF rankings.
- **Reranked hybrid:** RRF plus inspectable exact-phrase, term-coverage, symbol/date, and source-type features.
- **Citation proxy:** labeled relevance of the top three sources plus expected-term coverage. It is not a human groundedness judgment.

## Limitations

- Sample fixture corpus, not production briefing history.
- TF-IDF is a sparse offline vector baseline; it does not estimate Gemini embedding or pgvector quality.
- Citation metrics are proxies based on labeled relevance and expected terms, not human judgments of generated answers.
- Latency is local in-memory search over the fixture corpus and excludes network, database, embedding, and LLM time.
- The fixture is small enough for regression testing, not for claiming production retrieval quality.
