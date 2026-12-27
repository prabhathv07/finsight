# FinSight on Kubernetes

This directory contains Kustomize manifests for FinSight's single FastAPI
service. The dashboard is served by the same application; there is no separate
worker deployment. The daily briefing remains a scheduled script/job outside
this base. PostgreSQL is external, matching the current Neon-based production
setup, so no database StatefulSet is included.

These manifests are validated in tests. They have **not** been deployed to a
Kubernetes cluster as part of this proof, and the current production service
remains on Render.

## Layout

- `base/configmap.yaml` — non-secret runtime configuration.
- `base/deployment.yaml` — one replica, `Recreate` strategy, `/health`
  readiness/liveness probes, resource requests/limits, and a restricted
  container security context.
- `base/service.yaml` — ClusterIP service on port 80 to container port 8000.
- `base/secret.example.yaml` — placeholder keys only; not applied by Kustomize.
- `base/ingress.example.yaml` — example host/TLS wiring; not applied by
  Kustomize.

## Before applying

1. Build and publish an image from the repo `Dockerfile`, then replace
   `ghcr.io/prabhathv07/finsight:latest` in `base/deployment.yaml` or override
   it in an overlay.
2. Replace the example `EMAIL_FROM`, `MAILING_ADDRESS`, and
   `PUBLIC_BASE_URL` values in `base/configmap.yaml` or an overlay.
3. Create `finsight-secrets` from real values stored outside Git. Required
   keys depend on the enabled backends; see `secret.example.yaml`.
4. Render and inspect the manifests:

   ```bash
   kubectl kustomize deploy/k8s/base
   ```

5. Apply only after the rendered output and Secret are correct:

   ```bash
   kubectl apply -k deploy/k8s/base
   kubectl rollout status deployment/finsight-api
   kubectl port-forward service/finsight-api 8000:80
   curl http://localhost:8000/health
   ```

## Scaling limitation

The deployment intentionally stays at one replica and has no HPA. FinSight's
signup rate limiter is in memory and the application is designed as a single
instance. Raising replicas before moving rate-limit/state handling to shared
storage would make limits inconsistent across pods.
