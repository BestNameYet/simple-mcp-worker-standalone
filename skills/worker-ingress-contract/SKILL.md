---
name: worker-ingress-contract
description: Enforces and verifies the Cloudflare Worker runbash ingress, VPC tunnel routing, SSE vs. JSON Accept negotiation, result preservation, and structured error normalization contract from FEATURE.md.
---

# Worker Ingress Contract

## Overview

This skill packages the Cloudflare Worker ingress and transport contract (`src/tools/runbash.ts` and `src/vpc-client.ts`) from `FEATURE.md` using a declarative `requirements.json` specification (`spec.schema.json`), typed resolver schema (`scripts/schema.py`), total evaluator (`scripts/evaluator.py`), and fixture tests.

## Bundle Layout

- `SKILL.md`: Contract rules and workflow.
- `references/requirements.json`: Declarative specification conforming to `requirements-compiler` (`spec.schema.json` + `enumerations.json`).
- `scripts/schema.py`: Frozen `WorkerIngressContext`, `RequirementResolution`, 8 `resolve_<key>` functions, and `WORKER_INGRESS_CONTRACT_REQUIREMENTS_SCHEMA`.
- `scripts/evaluator.py`: Total non-short-circuiting runner returning the 5 typed summary keys.
- `scripts/test_worker_ingress.py`: Unit tests verifying passing JSON/SSE contexts and failing violation contexts.

## Operational Rules

1. **Non-empty command validation:** Validate a non-empty command string (`$`) before forwarding.
2. **Single VPC tunnel endpoint:** Forward all `runbash` operations through `VPC_TUNNEL_SERVICE` to `http://vpc-tunnel.internal/mcp` (`POST /mcp`).
3. **Mode-scoped Accept header:** Request `Accept: text/event-stream` only for `child ` commands; request `Accept: application/json` for durable submissions and `jobs` lookups.
4. **Stateless transport:** Never spawn local OS processes or maintain independent job status in the Worker.
5. **Result and error fidelity:** Preserve `text`, `isError`, and `structuredContent`, ignore SSE heartbeats as tool content, and normalize missing binding, transport, HTTP, RPC, and response errors into structured tool errors.

## Workflow

1. Inspect `references/requirements.json` to review the 8 atomic contract requirements.
2. Collect observed Worker request/response fields into `WorkerIngressContext` (`scripts/schema.py`).
3. Run `python3 scripts/evaluator.py` and `python3 -m unittest scripts/test_worker_ingress.py -v` to verify conformance.
