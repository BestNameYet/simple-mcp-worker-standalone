#!/usr/bin/env python3
"""Evaluator runner for executing child-process requirement resolvers against a context."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

from schema import (
    CHILD_PROCESS_REQUIREMENTS_SCHEMA,
    ChildProcessExecutionContext,
    ChildProcessRequirementsSchema,
    RequirementResolution,
)


def evaluate_child_requirements(
    ctx: ChildProcessExecutionContext,
    schema: ChildProcessRequirementsSchema = CHILD_PROCESS_REQUIREMENTS_SCHEMA,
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
    sample_ctx = ChildProcessExecutionContext(request_id="req-1", command="echo hello")
    report = evaluate_child_requirements(sample_ctx)
    print(json.dumps(report, indent=2))
