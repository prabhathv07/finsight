from pathlib import Path

import yaml

from scripts.validate_k8s_manifests import validate

BASE = Path(__file__).resolve().parents[1] / "deploy" / "k8s" / "base"


def load(name):
    return yaml.safe_load((BASE / name).read_text(encoding="utf-8"))


def test_manifest_validator_passes():
    assert validate(BASE) == []


def test_deployment_is_single_replica_with_health_probes_and_resources():
    deployment = load("deployment.yaml")
    spec = deployment["spec"]
    container = spec["template"]["spec"]["containers"][0]

    assert spec["replicas"] == 1
    assert spec["strategy"]["type"] == "Recreate"
    assert container["readinessProbe"]["httpGet"]["path"] == "/health"
    assert container["livenessProbe"]["httpGet"]["path"] == "/health"
    assert container["resources"]["requests"] == {"cpu": "250m", "memory": "256Mi"}
    assert container["resources"]["limits"] == {"cpu": "500m", "memory": "512Mi"}
    assert {"configMapRef": {"name": "finsight-config"}} in container["envFrom"]
    assert {"secretRef": {"name": "finsight-secrets"}} in container["envFrom"]


def test_kustomization_excludes_placeholder_secret_and_ingress():
    kustomization = load("kustomization.yaml")
    assert kustomization["resources"] == [
        "configmap.yaml",
        "deployment.yaml",
        "service.yaml",
    ]


def test_secret_example_contains_placeholders_only():
    secret = load("secret.example.yaml")
    assert secret["stringData"]
    assert all(
        value.startswith("replace-with-") for value in secret["stringData"].values()
    )


def test_no_hpa_manifest_exists():
    kinds = {
        yaml.safe_load(path.read_text(encoding="utf-8")).get("kind")
        for path in BASE.glob("*.yaml")
    }
    assert "HorizontalPodAutoscaler" not in kinds
