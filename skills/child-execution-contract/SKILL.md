---
name: child-execution-contract
description: Enforces and verifies non-durable runbash child process execution requirements from FEATURE.md using a typed execution context, requirement resolver schema, and schema evaluator. Use when packaging, implementing, auditing, or testing child execution in BestNameYet/simple-mcp-worker-standalone.
---

# Child Execution Contract

## Overview

This skill packages the `runbash` child process contract (`child <command_line>`) from `FEATURE.md` together with its typed resolver return schema, runtime execution rules, and test evaluator. Child execution runs Bash in a separate backend process over a Cloudflare Worker `VPC_TUNNEL_SERVICE` and `POST /mcp` SSE stream without creating durable job records in SQLite.

## When to Use

Use this skill when:

* Implementing or reviewing child process execution (`child <command_line>`) and SSE heartbeat or cancellation behavior.
* Mapping `FEATURE.md` child requirements into a typed resolver schema where each key resolves to an evaluation function over an execution context (`ctx`).
* Running or updating evaluation checks and fixtures against child process runs.

Do not use this skill for durable detached job submission (`runbash` without `child `) or durable SQLite `jobs` lookups unless comparing mode boundaries.

## Bundle Layout

Keep bulky specifications, runtime code, and test suites outside `SKILL.md` using progressive disclosure:

* `SKILL.md`: Summary of contract rules, decision criteria, and workflow pointers.
* `references/requirements.json`: Canonical projection of child process requirements from `FEATURE.md`.
* `scripts/schema.py`: Typed `ctx` snapshot model, typed resolution result envelope with explicit type suffixes on keys, and `{requirement_key: resolver_fn}` mapping.
* `scripts/evaluator.py`: Schema runner that executes every resolver against a `ctx` snapshot and reports pass or fail status.
* `scripts/test_child_execution.py`: Unit and fixture tests verifying passing and failing `ctx` snapshots.

## Key Terms and Relationships

* **Execution context (`ctx`)**: Immutable snapshot of observed inputs, process isolation, stream bounds, SSE events, outcome category, and cancellation state for one `child <command_line>` call.
* **Requirement resolver**: Pure function `(ctx) -> RequirementResolution` that evaluates one requirement key from `references/requirements.json` and returns `satisfied`, `resolved_value`, and `evidence`.
* **Manager authority**: The backend orchestrator owns all child result and error envelopes; child code and captured `stdout` or `stderr` never act as MCP protocol envelopes or SSE heartbeat frames.

## Operational Rules and Decision Criteria

1. **Non-durability rule**: A child run satisfies non-durability only when zero SQLite rows are created across `jobs`, `job_attempts`, `job_events`, and `job_output`, no detached job ID is issued, and no detached supervisor is used.
2. **Ingress and SSE stream rule**: The Worker routes `child ` calls through `VPC_TUNNEL_SERVICE` to backend `POST /mcp` with `Accept: text/event-stream`, emits an immediate `ping` with payload `{}`, emits a `ping` every 10 seconds while pending, stops pinging once the manager produces the result, and emits exactly one final `response` event preserving the original request ID.
3. **Process isolation and stream rule**: Spawn a separate backend process with process-group isolation where supported, drain `stdout` and `stderr` concurrently to prevent pipe deadlocks, treat stream data strictly as data in the final result, enforce `RUNBASH_MAX_OUTPUT_CHARS` byte cap truncation flags, and decode invalid UTF-8 with replacement plus a warning rather than suppressing the result.
4. **Cancellation and cleanup rule**: When the client or stream cancels before completion, cancel the in-flight child task and terminate the child process or group as far as the host permits.
5. **Schema evaluation rule**: Execute all resolvers in `scripts/schema.py` via `scripts/evaluator.py` for every `ctx` snapshot so partial failures are reported explicitly instead of short-circuiting.

## Workflow

1. Read `references/requirements.json` to confirm the target requirement keys and mode constraints.
2. Update or inspect `scripts/schema.py` so every requirement key has a deterministic resolver function over `ctx`.
3. Collect `ctx` fields during execution or test setup in a `ChildProcessExecutionContext` instance.
4. Run `scripts/evaluator.py` and `scripts/test_child_execution.py` to verify all resolvers before committing changes.
