from __future__ import annotations

from typing import Any

from schema import validate_requirements_payload


def evaluate_ingress_request(payload: dict[str, Any]) -> dict[str, Any]:
    command = payload.get("command")
    if not isinstance(command, str) or not command.strip():
        return {"accepted": False, "reason": "missing_or_empty_command"}

    job_id = payload.get("job_id")
    if job_id is not None and (not isinstance(job_id, str) or not job_id.strip()):
        return {"accepted": False, "reason": "invalid_job_id"}

    return {
        "accepted": True,
        "command": command.strip(),
        "job_id": job_id.strip() if isinstance(job_id, str) else None,
        "test_authoring_scope": "implementer_during_or_after_implementation",
    }


def evaluate_contract_bundle(requirements: dict[str, Any]) -> dict[str, Any]:
    errors = validate_requirements_payload(requirements)
    return {
        "valid": len(errors) == 0,
        "errors": errors,
    }
