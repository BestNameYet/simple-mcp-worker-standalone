from __future__ import annotations

import json
from pathlib import Path

from evaluator import evaluate_contract_bundle, evaluate_ingress_request
from schema import validate_requirements_payload


def test_requirements_shape_reference_is_valid() -> None:
    req_path = Path(__file__).resolve().parent.parent / "references" / "requirements.json"
    data = json.loads(req_path.read_text(encoding="utf-8"))
    assert validate_requirements_payload(data) == []
    evaluation = evaluate_contract_bundle(data)
    assert evaluation["valid"] is True
    assert evaluation["errors"] == []


def test_evaluate_ingress_request_accepts_and_rejects() -> None:
    accepted = evaluate_ingress_request({"command": "echo ok"})
    assert accepted["accepted"] is True
    assert accepted["command"] == "echo ok"

    rejected = evaluate_ingress_request({"command": "   "})
    assert rejected["accepted"] is False
    assert rejected["reason"] == "missing_or_empty_command"
