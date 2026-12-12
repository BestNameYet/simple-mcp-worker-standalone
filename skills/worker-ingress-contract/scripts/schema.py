from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class TestFeatureShapeRef:
    """Optional structural shape reference for implementer-authored test_<feature>.py."""

    owner_scope: str = "implementer"
    timing: str = "during_or_after_implementation"
    apriori_allowed: bool = False
    file_pattern: str = "test_<feature>.py"
    targets_implemented_files: bool = True
    expected_checks: tuple[str, ...] = (
        "valid_ingress_payload",
        "durable_job_id_assignment",
        "invalid_payload_rejection",
        "implemented_module_coverage",
    )


@dataclass
class IngressContractSpec:
    contract: str = "worker-ingress-contract"
    version: str = "1.1.0"
    branch: str = "feature/durable-runbash-jobs"
    test_shape: TestFeatureShapeRef = field(default_factory=TestFeatureShapeRef)


def validate_requirements_payload(data: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if data.get("contract") != "worker-ingress-contract":
        errors.append("contract must be 'worker-ingress-contract'")

    shape = data.get("test_feature_shape_reference")
    if shape is not None:
        if not isinstance(shape, dict):
            errors.append("test_feature_shape_reference must be an object")
        else:
            if shape.get("owner_scope") != "implementer":
                errors.append("test_feature_shape_reference.owner_scope must be 'implementer'")
            if shape.get("apriori_allowed") is not False:
                errors.append("test_feature_shape_reference.apriori_allowed must be false")
            if shape.get("targets_implemented_files") is not True:
                errors.append(
                    "test_feature_shape_reference.targets_implemented_files must be true"
                )
            pattern = shape.get("file_pattern")
            if not isinstance(pattern, str) or not pattern.startswith("test_") or not pattern.endswith(".py"):
                errors.append("test_feature_shape_reference.file_pattern must match test_<feature>.py")
    return errors
