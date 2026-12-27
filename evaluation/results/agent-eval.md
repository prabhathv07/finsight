# FinSight deterministic agent evaluation

Dataset: `finsight-deterministic-agent-fixture-v1` — 24 labeled cases.

Router: deterministic rule-based baseline/mock. **This is not an LLM evaluation.**

| Metric | Result |
|---|---:|
| Tool-selection accuracy | 1.000 |
| Symbol-extraction accuracy | 1.000 |
| Grounded/abstention outcome accuracy | 1.000 |
| Citation present when grounding expected | 1.000 |
| Citation included in answer when grounding expected | 1.000 |
| Median latency | 0.538 ms |
| p95 latency | 2.857 ms |

## Limitations

- Deterministic router baseline, not an LLM tool-selection evaluation.
- Sample fixture data only; no production database or live market data.
- Grounded means the composer returned cited tool evidence or correctly abstained; it is not a human answer-quality judgment.
- Latency excludes network, database, embedding, and LLM time.
