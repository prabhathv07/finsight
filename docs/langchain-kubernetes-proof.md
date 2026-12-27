# LangChain and Kubernetes proof

This document describes two optional, project-level additions to FinSight.
They are evidence of implementation and testing in this repository, not a
claim that LangChain or Kubernetes is used in the current Render production
deployment.

## LangChain integration

`langchain_integration/` wraps the existing read-only `FinSightMCPService`:

- `FinSightRetriever` implements LangChain's `BaseRetriever` interface over
  the existing hybrid-rerank briefing search. Returned documents carry
  `source_id`, `citation`, `run_date`, `source`, symbols, score, rank, method,
  component scores, data mode, and the service note as metadata.
- `build_tools(service)` returns LangChain `StructuredTool` objects for
  `search_briefings`, `get_symbol_history`, `compare_symbols`, and
  `explain_indicator`, each with a Pydantic input schema.
- `build_structured_answer_chain(service)` returns a LangChain runnable that
  retrieves evidence and returns a validated `StructuredAnswer` Pydantic
  model. Without a chat model it is deterministic and extractive: it returns
  cited excerpts and makes no network/model call. With a LangChain chat model,
  it uses a prompt plus `PydanticOutputParser` and rejects citations that were
  not present in the retrieved evidence.

Install and run the offline sample demo:

```bash
pip install -r requirements-langchain.txt
python -m langchain_integration "How did semiconductors perform?" --top-k 3
```

The production FastAPI app does not import this package. `langchain-core` is
kept in `requirements-langchain.txt`, separate from `requirements.txt`, so the
Render deployment is unchanged unless the integration is explicitly used.

### Limitations

- Sample mode uses deterministic fixture briefings and market history. It is
  not live market data or production briefing history.
- The default chain is extractive, not an LLM agent. It proves retriever,
  tool, runnable, and structured-output integration; it does not prove
  production LangChain agent quality.
- Database mode remains explicit and read-only through the existing service.

## Kubernetes manifests

`deploy/k8s/base/` contains Kustomize manifests for the single FastAPI
service: ConfigMap, Deployment, and ClusterIP Service. The dashboard is part
of the same app, PostgreSQL is external, and the daily briefing script is not
turned into a separate worker deployment.

The Deployment uses one replica, `Recreate` strategy, `/health` readiness and
liveness probes, resource requests/limits, ConfigMap/Secret environment
wiring, and a restricted container security context. `secret.example.yaml`
contains placeholder values only and is not included in Kustomize.
`ingress.example.yaml` is also an example and is not applied by default.

Validate locally:

```bash
pip install -r requirements-dev.txt
python scripts/validate_k8s_manifests.py
kubectl kustomize deploy/k8s/base
```

The second command requires `kubectl`; the Python validator and tests check
the service-specific invariants without a cluster.

### Limitations

- These manifests have not been deployed to a Kubernetes cluster for this
  proof. Current production remains Render + Neon.
- The image name, public URL, sender, and mailing address are placeholders
  that must be replaced in an overlay before applying.
- There is intentionally no HPA and replicas stay at one. The in-memory
  signup rate limiter and single-instance design must move to shared state
  before horizontal scaling is correct.
