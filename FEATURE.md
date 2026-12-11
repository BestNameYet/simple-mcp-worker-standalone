# Feature Design: Durable runbash Jobs, SQLite Authority, and Contained Child Execution

## 1. Purpose and scope

The project exposes one MCP tool, runbash, for executing Bash commands on the host through the Python backend. It supports three modes:

| Mode | Input convention | Completion behavior | Durable job record |
|---|---|---|---|
| Asynchronous submission | Ordinary command | Return promptly with a job ID; retrieve later | Yes |
| Job lookup | jobs followed by a job ID | Return latest committed state and captured output | Reads existing record |
| Completion-oriented execution | child followed by a command line | Wait for process outcome and return it in the same tool call | No |

The Python service, orchestration layer, and SQLite database form the execution control plane. Bash is an untrusted workload and always runs in a separate process on the backend host. Every public operation (child execution, durable submission, and job lookup) enters through the same Cloudflare Worker VPC_TUNNEL_SERVICE binding and the same backend POST /mcp endpoint. The tunnel is the common request/response transport; it does not itself spawn OS processes. The backend creates and supervises all Bash and detached-runner processes. No Worker-side or standalone local launcher is an alternate public execution path. The Worker and tunnel are not authoritative for execution state.

This document distinguishes the current implementation from the target database design. The current SQLite implementation is a working first version. The normalized schema, transactional transition API, attempt ownership, event history, and segmented output described below are target architecture, not claims about already completed implementation.

## 2. Architectural responsibilities

### Python backend — src/server.py

- Hosts FastAPI /mcp and /health endpoints.
- Validates JSON-RPC requests and runbash arguments.
- Assigns a durable job ID at request ingress, before full argument validation.
- Routes normal commands to durable job submission, jobs lookups to SQL retrieval, and child commands to completion-oriented supervision.
- Constructs MCP result and error envelopes. A Bash process never constructs an MCP response.
- For child requests, streams internal heartbeat events until the manager has a final response envelope.

### SQLite job manager — src/job_manager.py

- Owns durable job creation, retrieval, lifecycle state, output persistence, and recovery.
- Commits the initial received record before validation begins.
- Persists validation outcomes and later lifecycle transitions.
- Commits a job record before dispatching its detached supervisor.
- Provides the authoritative record used by jobs lookup.

### Detached supervisor

The detached Python worker runs independently of the original MCP request lifetime. It starts Bash in an isolated process group where supported, drains stdout and stderr concurrently, enforces the configured timeout, and reports output and terminal outcome to the job manager. It does not own durable job identity and does not construct MCP responses.

### Cloudflare Worker — src/tools/runbash.ts and src/vpc-client.ts

The Worker registers the public MCP tool and forwards every call through the same VPC tunnel and backend endpoint, regardless of operation type. It preserves backend text, isError, and structuredContent in the MCP result. It requests an SSE response only for child calls; normal submissions and job lookups use JSON. It is a transport and presentation layer and must not independently maintain job status.

## 3. Public command and ingress contract

The public tool accepts an object with exactly one required property, the dollar-sign property whose value is the command line. The command must be a non-empty string. Additional properties are rejected. Validation checks request shape and admissibility; it does not validate Bash syntax or predict command success.

The prefixes child and jobs are reserved operation selectors and are parsed before normal Bash dispatch. A literal Bash command beginning with either prefix is currently ambiguous and is interpreted as that operation. This limitation must be resolved before treating those prefixes as a stable long-term command protocol.

### 3.1 Job identity is allocated before validation

For every invocation classified as a durable asynchronous submission, the backend must:

1. Receive the request and perform only the minimum operation-routing inspection needed to distinguish child execution and jobs lookup from durable submission.
2. Generate a unique job ID immediately at ingress, before calling the full argument validator or any equivalent validation routine.
3. Insert a jobs row with status received, the submission timestamp, and the raw submitted input in a safe serializable representation. Commit this row.
4. Only after that commit, run full argument and command validation.
5. Persist the validation result and its message against the same job ID.
6. If validation succeeds, transition the job to queued and proceed to dispatch.
7. If validation fails, transition the job to terminal status rejected, preserve the validation result and error details, and do not launch a process.

Therefore, an invalid durable submission still has a job ID and a durable SQL record. It is not silently discarded. The rejected record remains queryable by that ID and includes the validator's explanation. This applies to malformed arguments, missing command values, empty commands, and unexpected properties once the request has been classified as a durable submission.

If the initial insert or commit fails, the backend must not run validation, dispatch a process, or return a successful durable-submission acknowledgement. It may return a request-level database error, but it must not claim that a durable job exists.

The child and jobs operation modes are not durable submissions. They do not receive a durable job ID. The JSON-RPC request ID is transport correlation metadata and is not a job ID.

### 3.2 Normal asynchronous submission

After ingress identity creation and validation:

1. A valid job is committed in queued state.
2. The dispatcher atomically claims queued by changing it to dispatching; only the caller that wins this SQL compare-and-update may launch the supervisor.
3. Only after the claim commits, the backend launches the detached Python supervisor associated with the same job ID.
4. The backend returns an acknowledgement without waiting for Bash completion. It includes the original input, job ID, persisted status, creation timestamp, and validation status/message.
5. The detached supervisor executes the command and persists partial output and the final outcome.

If supervisor launch fails after the row is committed, the existing job row is marked failed with launch details. No replacement job ID is generated.

### 3.3 Job retrieval

The jobs operation accepts one job ID. The backend reads the canonical job record from SQLite and returns its current committed status, timestamps, validation outcome, attempt/process metadata where available, exit code, partial or final stdout/stderr, truncation flags, and structured error details.

Retrieval must not wait for the process, query a live process to determine status, or depend on the supervisor still existing. Unknown identifiers return a structured not_found result.

### 3.4 Completion-oriented child execution

The child operation accepts a command line. It uses the same subprocess isolation, timeout, output capture, and error-normalization principles as durable jobs, but does not create a job ID, durable job row, attempt row, event, or output record. It waits asynchronously for the process outcome and returns the complete structured result in the MCP tool response. Waiting must not block the Python event loop.

Stdout and stderr are captured as data; process output is never interpreted as an MCP response or error envelope. Results cover success, nonzero exit, timeout, launch failure, abnormal termination, output decoding issues, cleanup issues, and supervisor exceptions. The manager/orchestrator owns all child status, error, and MCP response construction. Child code cannot fail silently or emit its own manager-level failure response.

## 4. Child heartbeat streaming contract

The Worker requests text/event-stream for child calls. The Python backend reuses the existing POST /mcp endpoint and returns an internal SSE stream:

1. Immediately emit a ping event with an empty JSON data payload.
2. Emit another ping every 10 seconds while the child supervisor is pending.
3. When the manager receives the child result object, stop pinging.
4. Emit exactly one final response event containing the complete JSON-RPC response envelope and preserving the original request ID.
5. The Worker consumes heartbeat events, ignores them as tool content, parses the final response event, and resolves the original MCP tool call with text, isError, and structuredContent.

Child stdout/stderr are never sent as SSE protocol events. They are fields in the final manager-created result object. A child failure is a structured tool-level failure in the final response, not a stream failure. A transport disconnect or backend/host failure can still prevent delivery; the guarantee is that a handled child-process outcome does not itself suppress response construction.

The current backend stream cancels the in-flight child task when the stream is cancelled. The supervisor must terminate the child process/group and complete cleanup on cancellation as far as the host permits.

## 5. Shared subprocess containment contract

Both durable jobs and child use the same execution boundary and handle these outcomes:

| Outcome | Required handling |
|---|---|
| Exit code zero | Success, stdout, stderr, and exit code |
| Nonzero exit | Failure, available stdout/stderr, and nonzero exit code |
| Shell syntax error or command not found | Treat as subprocess result; preserve stderr and exit code |
| Timeout | Enforce deadline, attempt process/group cleanup, preserve available output, report timed_out |
| Process crash or abnormal termination | Report failure/interruption and preserve recoverable output and metadata |
| Process launch failure | Structured launch error; no uncaught exception |
| Python supervisor exception | Structured execution error; preserve recoverable output |
| Output decoding failure | Decode with replacement and report a warning; do not suppress result construction |
| Cleanup failure | Record/report cleanup failure where possible; do not suppress result construction |

Capture stdout and stderr concurrently to avoid full-pipe deadlocks. Apply an explicit per-stream output-size policy. A truncated result must explicitly indicate truncation. The current implementation retains a bounded prefix; its configured limit is named RUNBASH_MAX_OUTPUT_CHARS, although the capture buffer is byte-oriented. The naming/units should be corrected or explicitly documented as bytes in a later implementation pass.

The durable supervisor may persist partial output while the process runs. The child supervisor returns its bounded output directly to the manager and does not persist it in the jobs database.

## 6. SQLite is the authoritative source of truth

### 6.1 Authority rule

For every durable submission, SQLite is the sole authority for job identity and original input, validation outcome, canonical lifecycle status, execution attempt identity and ownership, timestamps and exit outcome, captured output and truncation metadata, structured errors, and lifecycle history.

The detached runner, Bash process, in-memory Popen objects, process IDs, Worker, VPC tunnel, and SSE stream are not sources of truth. They may provide execution evidence or transport, but all durable job observations must be read from committed SQL state.

A process PID is diagnostic metadata only. It is not a stable ownership token and must not authorize a write. A process being alive does not by itself prove that it owns the current job attempt.

### 6.2 Target normalized schema

The implemented schema consists of a schema-version table and four related operational tables. The normalized schema is applied through an additive migration that preserves existing jobs.

#### schema_migrations

Tracks applied schema versions, migration identifiers, and application timestamps. Migrations are ordered, safe to apply, and must not discard existing job records.

#### jobs — canonical current state

One row per durable submission, including submissions rejected during validation.

| Column | Purpose |
|---|---|
| job_id | Primary key; generated at ingress before validation |
| submitted_input_json | Original submitted argument payload in serializable form |
| command | Extracted command when available; nullable for malformed input |
| status | Canonical current lifecycle state |
| validation_status | pending, success, failure, or error |
| validation_message | Original validator message |
| created_at | Ingress/submission timestamp |
| updated_at | Last committed canonical state change |
| started_at | First execution start, nullable |
| finished_at | Terminal timestamp, nullable |
| current_attempt | Current attempt number; null before dispatch |
| exit_code | Final process exit code, nullable |
| error_code | Normalized failure category, nullable |
| error_message | Human-readable failure detail, nullable |
| version | Monotonically increasing row revision |
| stdout_bytes / stderr_bytes | Total bytes observed for each stream |
| stdout_truncated / stderr_truncated | Whether retained output is incomplete |

The jobs row owns canonical status. Related tables contain attempt details, event history, and output data; they must not establish a competing job status.

#### job_attempts — execution ownership

One row per execution attempt. The no-retry policy means at most one execution attempt per job. Retaining an attempts table gives each execution an explicit identity and protects historical execution metadata.

| Column | Purpose |
|---|---|
| job_id, attempt_no | Composite parent/attempt identity |
| attempt_id | Unique, unguessable attempt token |
| status | Attempt-specific state |
| worker_id | Unique supervisor identity |
| lease_expires_at | Ownership lease deadline |
| runner_pid | Supervisor PID for diagnostics only |
| process_pid | Bash PID for diagnostics only |
| started_at, finished_at | Attempt timestamps |
| exit_code | Attempt exit code |
| error_code, error_message | Attempt-specific failure detail |

Every supervisor write must identify the current attempt_id and worker_id. A stale supervisor cannot update a newer attempt. The database verifies the attempt token and current job revision/status as part of the same transaction as the write.

#### job_events — append-only lifecycle history

Every meaningful lifecycle transition is recorded as an immutable event.

| Column | Purpose |
|---|---|
| event_id | Monotonic event identifier |
| job_id | Parent job |
| attempt_id | Associated attempt, nullable before execution |
| event_type | accepted, validated, rejected, queued, claimed, started, output_updated, completed, timed_out, interrupted, and related events |
| from_status, to_status | Transition evidence |
| occurred_at | UTC event timestamp |
| details_json | Structured event-specific metadata |

Events are append-only. The event log explains how a job reached its current state; it does not replace jobs.status as the canonical current value.

#### job_output — append-only bounded output segments

Output is persisted as ordered segments rather than repeatedly rewriting the entire output string on every poll interval.

| Column | Purpose |
|---|---|
| job_id | Parent job |
| attempt_id | Producing attempt |
| stream | stdout or stderr |
| sequence | Monotonically increasing segment number per stream/attempt |
| captured_at | Capture timestamp |
| data | Output bytes |

Use a unique key on job_id, attempt_id, stream, sequence and foreign keys to the owning job and attempt. Output retention is bounded by explicit byte limits. Truncation and total observed byte counts are maintained in the canonical job record. Retrieval concatenates retained segments in sequence order.

### 6.3 SQLite configuration and transactions

| Setting | Policy |
|---|---|
| Journal mode | WAL |
| Synchronous mode | FULL |
| Foreign keys | Enabled on every connection |
| Busy timeout | 15 seconds initially; configurable if workload requires |
| Write transactions | Explicit transactions; BEGIN IMMEDIATE for claims and lifecycle transitions |
| Connections | Short-lived connections; never share a SQLite connection across worker threads |
| Database location | Persistent local user-data directory; override with RUNBASH_DB_PATH |
| Schema evolution | Versioned migrations tracked in schema_migrations |
| Output retention | Explicit per-stream byte cap; no automatic deletion policy |

A state transition and its corresponding job_events insert must commit atomically. A failed transaction changes neither canonical state nor event history. Output-segment inserts and corresponding output counters/truncation metadata must also be transactionally consistent.

### 6.4 Transactional state-transition API

All authoritative lifecycle writes pass through one job-manager transition API. Callers may request a transition but may not issue arbitrary updates to jobs.status.

The API must begin a write transaction, read and verify the current job state and row version, verify that the requested transition is legal, verify the active attempt_id and worker_id for execution updates, apply a conditional update using expected status/version/attempt token, increment version and update updated_at, append the corresponding immutable job_events record, and commit both changes together.

A failed compare-and-swap, stale attempt token, illegal transition, or terminal-state update is rejected without changing the record. Database constraints independently restrict allowed status values, nonnegative counters, valid stream names, and uniqueness of attempt/segment identifiers.

## 7. Lifecycle state machine

| State | Meaning | Terminal? |
|---|---|---|
| received | ID allocated and initial record committed; validation not completed | No |
| queued | Validation succeeded; eligible for one dispatch | No |
| dispatching | Dispatcher claimed the job and is establishing the sole execution attempt | No |
| running | Owning supervisor has started Bash | No |
| rejected | Validation failed; no process was dispatched | Yes |
| succeeded | Bash exited with code zero | Yes |
| failed | Launch, supervision, or Bash execution failed | Yes |
| timed_out | Execution deadline exceeded | Yes |
| interrupted | Execution outcome cannot be established safely after loss of ownership | Yes |

Legal transitions:

| From | To | Authorized actor / condition |
|---|---|---|
| received | queued | Validator succeeded; persist validation success |
| received | rejected | Validator failed or returned an error; persist its message |
| queued | dispatching | Dispatcher atomically claims the job |
| dispatching | running | Current attempt supervisor confirms Bash started |
| dispatching | failed | Supervisor launch failure confirmed |
| running | succeeded | Current supervisor records exit code zero |
| running | failed | Current supervisor records nonzero exit or execution failure |
| running | timed_out | Current supervisor enforces the execution deadline |
| dispatching / running | interrupted | Recovery determines ownership expired and outcome cannot be established |

Terminal states are immutable. A late update cannot move a terminal job back to a nonterminal state or change its terminal result. Any exceptional administrative correction must be a separate audited operation/event, never a silent overwrite.

## 8. Dispatch, ownership, and no-retry policy

### 8.1 Single-attempt policy

Durable jobs are never automatically retried. The dispatcher atomically changes a job from queued to dispatching before launching the supervisor, so only one caller can win the dispatch claim. The system makes one dispatch attempt for each valid durable submission. It must not rerun an ambiguous command after a crash or uncertain launch result. A retry of arbitrary Bash can repeat external side effects, including file changes, deployments, payments, or remote API calls.

There is no user-facing retry operation in this design. If retry support is ever proposed, it requires a new explicit job submission with a new job ID; it must not silently reuse or reset the old job record.

### 8.2 Ownership and stale writers

- Each execution has an attempt_id and worker_id recorded in SQL.
- A supervisor may write only while its attempt token matches the active attempt and the job is in a compatible nonterminal state.
- A process ID is diagnostic evidence only; PID liveness is not ownership.
- A lease/heartbeat can identify stale ownership, but lease expiration alone does not prove that Bash did not execute or complete an external side effect.
- Once a job's execution outcome is ambiguous, recovery marks it interrupted; it does not redispatch it.
- All output and terminal updates are conditional on the active attempt identity and current row version.

### 8.3 Crash windows and recovery

- received: validation did not reach a committed result. Recovery must not infer validity or dispatch the command. Record a validation/recovery failure or leave it available for a safe validation continuation, according to the implemented recovery policy.
- queued: validation is durably successful and no dispatch claim has been committed. Startup recovery may claim it for its first and only dispatch.
- dispatching with a live lease but no recorded runner PID: this may be the short claim-to-launch window; recovery leaves it alone until the lease expires.
- dispatching: launch may or may not have occurred. If execution cannot conclusively be established as not started, mark interrupted; do not launch a second time.
- running: if the owning supervisor is demonstrably alive and still owns the attempt, leave it running. If ownership is lost and process outcome cannot be established, terminate any safely identifiable orphan and mark interrupted.
- Terminal jobs: never redispatch or rewrite their outcome.

The exact process-tree discovery/termination mechanism is platform-dependent. PID reuse and Windows process semantics make PID-only recovery insufficient. Attempt tokens and persisted state are authoritative; OS process inspection is supplementary evidence.

This policy deliberately prefers at-most-once dispatch over possible duplicate execution. It does not claim exactly-once execution of arbitrary external side effects.

## 9. Validation and error boundaries

- Every validator outcome is normalized to valid, status, non-empty message, command, and structured error fields.
- Validation status is separate from execution status. Validation success means the request is admissible; it does not predict Bash success.
- The validator's original message is persisted and reused in the acknowledgement or rejection response.
- The durable job ID and initial received row exist before full validation.
- Invalid input becomes a persisted rejected job and creates no process attempt.
- Initial database failure prevents validation and dispatch from proceeding as a durable job.
- Failures after initial insertion are represented against the same job ID.
- Child execution uses the same validation boundary but has no durable job record; it returns a structured immediate rejection/result.
- Subprocess and supervisor exceptions are caught at the execution boundary. Cleanup, decoding, and serialization failures must not suppress a constructible manager response.

## 10. Implemented SQLite repository

The implementation in src/job_manager.py uses Python's standard-library sqlite3. Its default path is ~/.local/share/simple-mcp-server/jobs.sqlite3; RUNBASH_DB_PATH overrides it.

The repository now implements the normalized schema described above:

- schema_migrations records the applied baseline migration.
- jobs is the canonical current-state row, including original input, validation, lifecycle version, active attempt ownership, error metadata, output byte counts, and compatibility output fields.
- job_attempts stores the single permitted attempt, its unique attempt token, worker identity, lease, process metadata, and terminal result. A unique job_id constraint enforces at most one attempt.
- job_events stores append-only lifecycle and output events. Database triggers reject event updates and deletes.
- job_output stores ordered, append-only stdout/stderr byte segments with per-stream sequence numbers and foreign keys to the owning job and attempt.

The migration upgrades the existing jobs table in place, adds missing columns, preserves existing records, creates normalized tables/indexes/triggers, records the migration, and backfills a legacy_imported event for pre-existing rows. It is idempotent.

All SQLite connections enable foreign keys and a 15-second busy timeout. The database uses WAL and synchronous FULL. Writes use short-lived connections and explicit BEGIN IMMEDIATE transactions for claims and ownership-sensitive operations.

The repository exposes submission creation, validation persistence, one-time dispatch, atomic job/attempt transitions, attempt metadata updates, lease renewal, bounded output append, canonical job retrieval, attempt/event/output retrieval, filtered/paginated job listing, database integrity diagnostics, and explicit WAL checkpointing. State changes and their lifecycle events commit together. Output segments and counters/truncation state commit together. Checkpointing does not delete job data.

The detached worker receives job_id, attempt_id, and worker_id. It verifies ownership before starting; its lifecycle, heartbeat, output, and terminal writes are conditional on that identity. Stale workers cannot append output or finish a job. Output is retained as bounded byte segments, while total observed bytes and truncation flags remain in the canonical job row. Terminal state and attempt state are finalized in one transaction.

The single-attempt/no-retry rule is enforced in SQL by a unique attempt per job and by the atomic queued-to-dispatching claim. Startup recovery may dispatch a still-queued job because no attempt was claimed; it marks ambiguous dispatching/running work interrupted and never dispatches that work again.

The detached worker runs Bash separately, drains both output pipes concurrently using reader threads, retains bounded output prefixes, appends output segments as they arrive, renews its ownership lease, enforces RUNBASH_JOB_TIMEOUT_SECONDS, and persists a terminal outcome. RUNBASH_MAX_OUTPUT_CHARS is a per-stream byte cap despite the legacy variable name.

Remaining implementation limitations:

- The initial migration is the only migration currently defined. Future schema changes require additional numbered migration functions.
- Process identity still uses operating-system PIDs as supplementary recovery evidence. PIDs are not ownership tokens; attempt_id and worker_id remain authoritative.
- There is no automatic retention/deletion policy for completed jobs, events, or output. Records are retained until an explicit retention policy is designed.
- Existing legacy tables cannot gain every original-table CHECK constraint through ALTER TABLE; status and counter guard triggers enforce those invariants for migrated databases.
- PID reuse and platform-specific process-tree behavior still limit how confidently an orphaned Bash process can be terminated. Ambiguous jobs are marked interrupted and never redispatched.

## 11. Configuration

| Variable | Current meaning |
|---|---|
| RUNBASH_DB_PATH | SQLite database file path |
| RUNBASH_JOB_TIMEOUT_SECONDS | Maximum runtime for a durable Bash job; default 300 seconds |
| RUNBASH_MAX_OUTPUT_CHARS | Per-stream output retention cap in bytes; legacy variable name retained for compatibility |
| Child timeout | Uses the child supervisor's configured/default timeout in src/server.py |
| Child heartbeat | 10 seconds between internal SSE pings |

The database must reside on persistent local storage. WAL mode must not be placed on a filesystem that does not correctly support SQLite shared-memory/WAL semantics. Cloudflare D1, KV, and Queues are not the source of truth for this local execution database.

## 12. Acceptance criteria

### Ingress and identity

1. Every durable asynchronous submission receives a unique job ID before full argument validation begins.
2. The initial received row is committed before validation is invoked.
3. A valid request transitions from received to queued, then is dispatched at most once.
4. An invalid request transitions from received to rejected, retains its ID and validator message, and launches no process.
5. If the initial insert/commit fails, validation and dispatch do not proceed and no successful durable acknowledgement is returned.
6. Child and jobs operations do not create durable job IDs or job rows.

### Execution and retrieval

7. Normal submission returns promptly with its job ID and persisted state.
8. The command runs independently of the original request lifetime.
9. jobs lookup reads committed SQL state and does not require a live runner.
10. Success, nonzero exit, launch failure, timeout, supervisor failure, and interruption remain represented in the same durable job record.
11. Partial output is retrievable while running and after abnormal termination whenever it was successfully committed.
12. Output truncation is explicit and output retention is bounded.

### Database authority and concurrency

13. SQLite is the only authoritative source of durable job status and results.
14. Every canonical transition and its event record commit atomically.
15. Every supervisor write is conditional on the active attempt identity and current state/version.
16. A stale supervisor cannot update a job owned by another attempt.
17. Terminal states cannot be changed by late execution updates.
18. Events are append-only and output segments are uniquely ordered per attempt and stream.
19. Schema migrations preserve all existing job records and are tracked by version.

### No retry and recovery

20. A durable job is dispatched at most once; the queued-to-dispatching claim is atomic.
21. A repeated or concurrent dispatch call cannot launch a second supervisor for the same job.
22. An ambiguous dispatching or running job is never automatically rerun.
23. Lost ownership with an unprovable outcome results in interrupted, preserving recoverable metadata and output.
24. Recovery decisions are committed to SQL and recorded in the event history.

### Child and transport

24. Child execution creates no durable job record and returns a structured result for every handled process outcome.
25. Child waiting does not block the Python event loop.
26. The backend emits an immediate SSE ping, then pings every 10 seconds while pending, then emits one final JSON-RPC response envelope.
27. The Worker consumes the internal SSE stream and returns the ordinary MCP tool result, including structuredContent and isError.
28. Child process output is never interpreted as an MCP envelope; manager/orchestration code owns all response construction.
29. Bash failure, timeout, launch failure, and handled supervisor exceptions do not crash the MCP service.

## 13. Non-guarantees and operational limits

- No exactly-once guarantee is made for arbitrary external side effects. The system uses at-most-once dispatch and conservative interruption handling.
- A backend/host crash, VPC disconnect, client disconnect, or transport failure can prevent response delivery even when process supervision behaved correctly.
- A PID alone cannot prove execution ownership or safely identify a process after PID reuse.
- SQLite durability depends on persistent storage with correct filesystem locking and WAL behavior.
- Captured output is bounded and may be truncated; it is not an unlimited transcript.
- Child mode is intentionally non-durable. If its request/transport is lost, there is no jobs record from which to recover its result.
