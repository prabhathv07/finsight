"""Validate FinSight Kubernetes manifests without needing a cluster.

This checks YAML shape and the invariants that matter for this service:
single replica, health probes, resources, ConfigMap/Secret wiring, Service
selector alignment, placeholder-only example Secret, and no HPA. It is not a
substitute for ``kubectl kustomize``/server-side validation before applying.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import yaml

BASE = Path(__file__).resolve().parents[1] / "deploy" / "k8s" / "base"


def load_yaml(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"{path.name} must contain one YAML mapping")
    return data


def validate(base: Path = BASE) -> list[str]:
    errors: list[str] = []

    def check(condition: bool, message: str) -> None:
        if not condition:
            errors.append(message)

    kustomization = load_yaml(base / "kustomization.yaml")
    resources = kustomization.get("resources", [])
    check(
        resources == ["configmap.yaml", "deployment.yaml", "service.yaml"],
        "kustomization must include only configmap, deployment, and service",
    )
    check(
        "secret.example.yaml" not in resources,
        "placeholder Secret example must not be applied by Kustomize",
    )
    check(
        "ingress.example.yaml" not in resources,
        "Ingress example must not be applied by Kustomize",
    )

    configmap = load_yaml(base / "configmap.yaml")
    check(configmap.get("kind") == "ConfigMap", "configmap.yaml kind must be ConfigMap")
    config = configmap.get("data", {})
    for key in ["PORT", "GEMINI_MODEL", "EMBED_MODEL", "EMAIL_BACKEND", "FINSIGHT_TZ"]:
        check(key in config, f"ConfigMap missing {key}")
    for secret_key in ["DATABASE_URL", "GEMINI_API_KEY", "FINSIGHT_API_TOKEN"]:
        check(secret_key not in config, f"ConfigMap must not contain {secret_key}")

    deployment = load_yaml(base / "deployment.yaml")
    check(deployment.get("kind") == "Deployment", "deployment.yaml kind must be Deployment")
    spec = deployment.get("spec", {})
    check(spec.get("replicas") == 1, "Deployment must stay at one replica")
    check(
        spec.get("strategy", {}).get("type") == "Recreate",
        "Deployment strategy must be Recreate for the single-instance app",
    )
    template = spec.get("template", {})
    labels = template.get("metadata", {}).get("labels", {})
    selector = spec.get("selector", {}).get("matchLabels", {})
    check(selector == labels, "Deployment selector must match pod labels")
    containers = template.get("spec", {}).get("containers", [])
    check(len(containers) == 1, "Deployment must contain exactly one container")
    if containers:
        container = containers[0]
        env_from = container.get("envFrom", [])
        check(
            {"configMapRef": {"name": "finsight-config"}} in env_from,
            "container must load finsight-config ConfigMap",
        )
        check(
            {"secretRef": {"name": "finsight-secrets"}} in env_from,
            "container must load finsight-secrets Secret",
        )
        for probe_name in ["readinessProbe", "livenessProbe"]:
            probe = container.get(probe_name, {}).get("httpGet", {})
            check(probe.get("path") == "/health", f"{probe_name} must use /health")
            check(probe.get("port") == "http", f"{probe_name} must use named http port")
        resources_spec = container.get("resources", {})
        check("requests" in resources_spec, "container resources.requests is required")
        check("limits" in resources_spec, "container resources.limits is required")
        check(
            container.get("ports", [{}])[0].get("containerPort") == 8000,
            "containerPort must be 8000",
        )

    service = load_yaml(base / "service.yaml")
    check(service.get("kind") == "Service", "service.yaml kind must be Service")
    check(
        service.get("spec", {}).get("selector") == labels,
        "Service selector must match pod labels",
    )

    secret = load_yaml(base / "secret.example.yaml")
    check(secret.get("kind") == "Secret", "secret.example.yaml kind must be Secret")
    for key, value in secret.get("stringData", {}).items():
        check(
            isinstance(value, str) and value.startswith("replace-with-"),
            f"Secret example {key} must be a replace-with placeholder",
        )

    ingress = load_yaml(base / "ingress.example.yaml")
    check(ingress.get("kind") == "Ingress", "ingress.example.yaml kind must be Ingress")

    for path in base.glob("*.yaml"):
        document = load_yaml(path)
        check(
            document.get("kind") != "HorizontalPodAutoscaler",
            "HPA must not be added until shared state/rate limiting exists",
        )

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=BASE)
    args = parser.parse_args()
    errors = validate(args.base)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print(f"Kubernetes manifests valid: {args.base}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
