---
name: worker-ingress-contract
description: Enforces durable runbash ingress, payload validation, job allocation, and downstream forwarding rules for worker-ingress-contract. Use when reviewing or validating worker ingress behavior, payload forwarding, or job allocation contracts on feature/durable-runbash-jobs.
---

# Worker Ingress Contract

Enforces the worker ingress boundary for durable `runbash` execution in `BestNameYet/simple-mcp-worker-standalone`.

## Scope & Responsibilities

- **Worker Ingress:** Validates incoming payload structure at the ingress boundary, assigns durable job identifiers downstream upon acceptance, and forwards accepted payloads without executing raw shell commands directly in ingress handlers.
- **Test Authoring Boundary (`test_<feature>.py`):** Writing `test_<feature>.py` belongs to the implementer's scope during or after feature implementation against the set of implemented files. It should almost never be created *a priori*. At most, `references/requirements.json` may define a structural shape reference for `test_<feature>.py`.

## Contract Artifacts

- `references/requirements.json`: Declarative ingress requirements and optional test shape reference.
- `scripts/schema.py`: Validation schema for ingress requirements and shape constraints.
- `scripts/evaluator.py`: Evaluates candidate payloads and contract compliance.
- `scripts/test_worker_ingress.py`: Unit and contract checks for the ingress contract scripts.
