#!/usr/bin/env python3
"""Evaluator runner for executing worker-ingress requirement resolvers against a context."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

from schema import (
    WORKER_INGRESS_CONTRACT_REQUIREMENTS_SCHEMA,
    RequirementResolution,
    WorkerIngressContext,
    WorkerIngressRequirementsSchema,
)


def evaluate_worker_ingress_requirements(
    ctx: WorkerIngressContext,
    schema: WorkerIngressRequirementsSchema = WORKER_INGRESS_CONTRACT_REQUIREMENTS_SCHEMA,
) -> dict[str, Any]:
    """Run every resolver in the schema and return a typed evaluation summary."""
    resolutions: list[RequirementResolution] = [resolver(ctx) for resolver in schema.values()]
    failed_keys = [item.requirement_key for item in resolutions if not item.satisfied]
    return {
        "all_satisfied<bool>": len(failed_keys) == 0,
        "total_checked<int>": len(resolutions),
        "failed_count<int>": len(failed_keys),
        "failed_keys<list[str]>": failed_keys,
        "resolutions<list[dict]>": [asdict(item) for item in resolutions],
    }


if __name__ == "__main__":
    sample_ctx = WorkerIngressContext(command="echo hello")
    print(json.dumps(evaluate_worker_ingress_requirements(sample_ctx), indent=2))
