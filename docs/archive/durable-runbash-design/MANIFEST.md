# Feature Branch Code Manifest

**Repository:** BestNameYet/simple-mcp-worker-standalone  
**Branch:** feature/durable-runbash-jobs  
**HEAD at inspection:** 78b6306 — Add detached.py runner for timeout-resilient command execution  
**Inspection date:** 2026-12-10  
**Scope:** Current working tree, including tracked modifications and untracked implementation files.

## 1. Scope and counting method

This inventory covers 23 non-generated project files: 19 Git-tracked files and 4 untracked files present at inspection. The untracked files are FEATURE.md, MANIFEST.md, src/job_manager.py, and tests/test_mcp_request.py. The tracked files README.md, src/index.test.ts, src/readme.md, src/server.py, src/tools/runbash.ts, and src/vpc-client.ts had local modifications.

This is an inventory of the working tree, not a claim that all listed implementation is committed to the feature branch or pushed to GitHub. The branch's local HEAD is 78b6306. The earlier Git inspection found no matching remote feature branch.

Line counts are physical text lines, including blank lines and comments. Python function counts use the AST and include nested functions. TypeScript counts include named function declarations, class methods, and object methods; anonymous callbacks and arrow-function callbacks are excluded. Test functions are included in the test-file count. Generated dependencies, caches, logs, and backup archives are excluded from the source inventory; the package lockfile itself is listed.

## 2. File inventory

| File | LOC | Declared functions / methods | Purpose |
|---|---:|---:|---|
| .gitattributes | 18 | 0 | Git text normalization and line-ending policy; defines LF handling for source/config/docs and Windows line endings for platform scripts. |
| .gitignore | 7 | 0 | Excludes dependencies, Wrangler state, Python bytecode/cache, logs, and other generated artifacts. |
| README.md | 33 | 0 | Project overview, Worker/backend topology, OAuth/MCP endpoints, runbash capability, and local operation instructions. |
| FEATURE.md | 414 | 0 | Detailed feature design and implementation contract: tunneled runbash ingress, child-command behavior, SQLite source of truth, job/attempt lifecycle, validation, output persistence, no-retry semantics, configuration, and acceptance criteria. |
| MANIFEST.md | 176 | 0 | This inventory. |
| detached.py | 138 | 4 | Earlier standalone detached-runner launcher. Quotes command tokens, creates a detached runner script/state directory, launches it, and exposes a CLI. It is not the current public runbash execution path described by the feature design. |
| package.json | 25 | 0 | npm package metadata and scripts for Wrangler deploy/dev, Node tests, and TypeScript type checking; declares runtime/dev dependencies. |
| package-lock.json | 4,388 | 0 | npm dependency lockfile. |
| tsconfig.json | 15 | 0 | TypeScript compiler configuration: ES2022 target, Bundler module resolution, strict checking, and no emitted output. |
| wrangler.jsonc | 58 | 0 | Cloudflare Worker configuration: entry point, compatibility flags/date, VPC tunnel service binding, OAuth KV, MCP Durable Object and migration, AI binding, observability, local port, and required secrets. |
| src/github-handler.ts | 210 | 1 | Hono routes for GitHub OAuth authorization, approval, callback, health, and fallback handling; performs upstream OAuth code exchange and persists user token information. |
| src/index.test.ts | 309 | 7 | Worker-side integration tests with mocked Cloudflare bindings and backend fetch. Tests routing, MCP tool registration/forwarding, OAuth/discovery routing, and SSE parsing across chunk boundaries. Contains 5 top-level test cases; their arrow callbacks are excluded from the function count. |
| src/index.ts | 22 | 2 | Worker entry point and MCP Durable Object class. Initializes the MCP server, registers runbash, and delegates incoming requests to the router. |
| src/job_manager.py | 1,064 | 28 | SQLite job repository and detached supervisor. Owns schema/migrations, pre-validation submission identity, validation outcomes, one-time dispatch, attempt ownership/leases, lifecycle events, output segments, job queries/health/checkpoint, subprocess launch/draining, timeout handling, and terminal-state persistence. |
| src/readme.md | 77 | 0 | Backend-specific documentation for the Python MCP/FastAPI service and its operational contract. |
| src/router.ts | 56 | 1 | Routes Worker requests to GitHub OAuth, OAuth discovery/token endpoints, authenticated MCP/SSE transports, or fallback handling. |
| src/server.py | 667 | 16 | Python backend service. Validates runbash requests; executes child operations or durable jobs; creates JSON-RPC success/error envelopes; exposes health and MCP HTTP/SSE endpoints; streams child-operation keepalives/results; and starts the FastAPI/Uvicorn service. |
| src/tools/runbash.ts | 29 | 1 | Registers the public MCP runbash tool, validates a non-empty command string with Zod, forwards it through the VPC backend client, and returns text plus structured result/error data. |
| src/utils.ts | 179 | 6 | Shared OAuth types, error-response class, sanitization, upstream authorization URL construction, authorization-code exchange, and redirect/token-response parsing. |
| src/vpc-client.ts | 146 | 4 | Worker-to-backend tunnel client. Sends JSON-RPC requests through the single VPC service binding, parses JSON/SSE responses, normalizes results, and converts transport/HTTP/protocol failures to structured tool errors. |
| src/workers-oauth-utils.ts | 511 | 17 | Worker OAuth support: cookie parsing/signing/verification, client and redirect validation, OAuth state, approval cookies, approved-client state, user-token storage, discovery, authorization/approval/token endpoints, and bearer authentication. |
| start_server.bat | 172 | 0 | Windows launcher/operations script for starting and checking the local backend and tunnel workflow. |
| tests/test_mcp_request.py | 667 | 58 | Python backend tests for validation, JSON-RPC/MCP behavior, submission-before-validation ordering, SQLite schema/migrations/constraints, attempt ownership, output persistence/caps, process failures/timeouts, child SSE, cancellation, and cleanup. The count includes test methods and nested test helpers. |

## 3. Function and method purpose inventory

### detached.py — 4 functions

- _build_command_string: safely quotes argument tokens into a shell command string.
- _runner_script: generates the detached runner script, including state/output handling.
- launch_detached: creates the job directory and launches the detached runner; returns launch metadata.
- main: parses CLI arguments and invokes the launcher.

### src/job_manager.py — 28 functions/methods

- _now: produces a UTC ISO-8601 timestamp.
- _connect: opens a SQLite connection and manages row configuration, foreign keys, busy timeout, commit/rollback, and close.
- JobManager.__init__: configures database/timeouts, initializes schema, and optionally runs orphan recovery.
- _initialize: applies additive schema migrations, indexes, triggers, and migration ledger updates without discarding legacy jobs.
- _event: appends a lifecycle event inside the caller's transaction.
- _transition: performs an expected-state/ownership-guarded state transition and appends its event atomically.
- _recover_orphaned_jobs: detects lost/stale supervisors and marks affected in-flight work interrupted; it does not redispatch.
- create_submission: allocates and commits the job identity and received record before validation.
- record_validation: persists validation result and transitions the received record to queued or rejected.
- dispatch: atomically claims one-time dispatch and creates the sole attempt before launching the detached supervisor; records launch failure.
- _finish_attempt: ownership-checked terminal finalization of job and attempt, including output/error metadata.
- update_attempt: updates permitted nonterminal attempt metadata only for the matching owner/token.
- start_attempt: atomically moves the claimed job and attempt into running.
- renew_lease: renews the current attempt lease while ownership remains valid.
- append_output: appends bounded stdout/stderr byte segments and updates byte/truncation counters under ownership checks.
- get: retrieves canonical job state and retained output.
- get_attempts: retrieves a job's attempt history.
- get_events: retrieves ordered lifecycle events after a cursor.
- get_output: reconstructs persisted output, optionally filtered by stream.
- list_jobs: lists jobs with optional status filtering and pagination.
- database_health: reports SQLite integrity, foreign-key, schema, and lifecycle diagnostics.
- checkpoint: runs an explicit WAL checkpoint without deleting job/event records.
- submit: compatibility convenience path combining submission, validation, and dispatch.
- _drain_output: concurrently drains a subprocess pipe into a bounded byte buffer and records truncation/observed-byte state.
- _output_snapshot: takes a thread-safe output snapshot and decodes captured bytes.
- _worker: executes one owned attempt, renews its lease, persists output, enforces timeout, and records terminal outcome/failure.
- nested persist_output: appends only newly captured output bytes to SQLite during worker execution.
- main: runs the detached worker CLI entry point.

### src/server.py — 16 functions/methods

- _validate_runbash_arguments: validates and normalizes public runbash arguments.
- _read_child_stream: drains a child output stream while retaining only the configured output prefix.
- _run_child_process: launches Bash in a contained process group, drains both streams, enforces timeout, cleans up, and returns a structured outcome.
- nested terminate_process_group: terminates the child process group and records cleanup errors.
- nested collect_output: awaits stream-drain tasks and captures bounded output.
- _execute_runbash: routes child execution, job lookup, and durable job submission operations.
- health: returns backend health and advertised tool information.
- _rpc_result: builds a JSON-RPC success envelope.
- _rpc_error: builds a JSON-RPC protocol error envelope.
- _handle_mcp_request: validates and dispatches one decoded JSON-RPC/MCP request.
- _is_child_tool_call: identifies requests selecting the immediate child-operation path.
- _stream_child_response: emits SSE keepalives and then the final JSON-RPC response envelope.
- nested events: generates the child SSE event stream and cancels/awaits the manager task on disconnect.
- mcp_endpoint: handles MCP JSON-RPC requests and selects ordinary or streaming response behavior.
- parse_args: parses local MCP server command-line options.
- main: starts the FastAPI application using Uvicorn.

### TypeScript Worker files

- src/github-handler.ts: getGitHubAuthorizeUrl builds the upstream GitHub authorization URL.
- src/index.ts: MyMCP.init initializes tool registration; the default export's fetch delegates requests to the router.
- src/router.ts: handleWorkerRequest dispatches OAuth, discovery, authenticated MCP/SSE, and fallback requests.
- src/tools/runbash.ts: registerRunbashTool registers the MCP tool and bridges its validated arguments/results to the backend.
- src/utils.ts: OAuthRequestError constructs typed OAuth errors; toResponse converts them to HTTP responses; sanitizeText bounds/sanitizes untrusted text; getUpstreamAuthorizeUrl builds the upstream URL; fetchUpstreamAuthToken exchanges authorization codes; parseRedirectCFResponse parses upstream response forms.
- src/vpc-client.ts: backendFailure creates a structured failure; toToolOutput normalizes RPC envelopes; readSseResponse consumes SSE response chunks; callBackendTool invokes the backend over the tunnel and normalizes failures.
- src/workers-oauth-utils.ts: parseCookies parses cookies; signValue and verifySignedValue sign/verify protected values; validateOAuthClient validates client metadata; createOAuthState and getOAuthState manage OAuth state; createSignedApprovalCookie and isClientApproved manage approval cookies; addApprovedClient persists approval; renderApprovalDialog generates the approval page; escapeHtml escapes rendered values; saveUserOAuthToken and getUserOAuthToken persist/retrieve user tokens; handleDiscovery serves OAuth metadata; handleClientAuthorization starts authorization; handleApproval processes user approval; handleToken handles token exchange; clientAuth enforces bearer authentication.
- src/index.test.ts: named test-support functions/methods set up module loading and mocked Durable Objects/environment. Five top-level test cases exercise routing, tool registration/forwarding, discovery/auth validation, and SSE parsing; test callbacks are anonymous.

### tests/test_mcp_request.py — 58 definitions

The test module's 58 Python function definitions consist of test methods, shared assertion/setup helpers, and nested monkeypatch/async helpers. Their purposes are grouped by behavior:

- Input contract: accepts a valid non-empty command; rejects wrong types, missing/empty values, non-object input, and extra properties; verifies validator messages and tool schema.
- MCP/JSON-RPC: validates request shape, tool selection, unknown-tool errors, success acknowledgements, and structured failure envelopes.
- Durable submission: proves ID/received-row commit precedes validation; invalid input remains recorded as rejected; initial database failure prevents validation/dispatch; dispatch claim prevents duplicate supervisor launch.
- SQLite authority: verifies normalized schema, migration ledger/idempotency, foreign keys, append-only lifecycle events, legacy migration, job/attempt/event/output persistence, listing/pagination, health, and WAL checkpoint behavior.
- Ownership and recovery: tests leases, stale-owner write/finalization rejection, recovery behavior, and terminal-state immutability.
- Process execution: tests nonzero exit, output bounds/truncation, timeout, launch failure, cleanup, and structured manager-owned failures.
- Child streaming: tests SSE keepalives, final response wrapping, disconnect cancellation, process-group termination, invalid UTF-8 handling, and the rule that child operations do not create durable job records.

## 4. Code style and architectural conventions

### TypeScript / Cloudflare Worker
- ES modules with explicit imports and exported entry points.
- Two-space indentation, semicolons, double-quoted strings, trailing commas where multiline, and explicit TypeScript types on public boundaries.
- Hono/Cloudflare Workers APIs and MCP SDK abstractions are used for routing and tool registration.
- Zod validates the public tool input before backend invocation.
- Backend calls are centralized in vpc-client.ts; the Worker does not directly spawn local processes.
- Failures are normalized into structured tool output rather than silently converted to success.
- Tests use Node's built-in test runner and mocked Cloudflare bindings.

### Python backend
- PEP 8-oriented four-space indentation, snake_case names, type annotations, and module-level constants.
- FastAPI/Starlette request/response abstractions and asyncio for the HTTP/SSE child-operation path.
- SQLite access is centralized in JobManager; lifecycle changes and events are transactionally coupled.
- Subprocess execution uses explicit process-group handling, bounded output capture, timeout enforcement, and cleanup.
- Durable jobs use a single dispatch/attempt policy; no automatic retry is implemented.
- JSON-RPC responses and errors are explicit structured envelopes.

### Documentation/configuration
- Markdown headings, tables, and fenced command examples.
- JSON/JSONC configuration uses consistent two-space indentation.
- start_server.bat is Windows command-shell automation; .gitattributes defines line-ending normalization.

## 5. Unimplemented functions, stubs, and suspicious placeholders

No explicit unimplemented function stubs were identified in the inspected source: no TODO, FIXME, NotImplementedError, or standalone ellipsis bodies were found.

The pass statements found are in exception-handling paths, not empty function bodies:

- src/job_manager.py: suppresses expected process-already-gone/stream-close cleanup errors; handles best-effort process termination; and preserves the durable nonterminal state if SQLite itself is unavailable during supervisor failure handling.
- src/server.py: suppresses expected process-already-gone errors and best-effort cancellation/cleanup exceptions while still re-raising request cancellation or returning a structured failure.

These are intentional best-effort cleanup/error-containment branches, not feature stubs. They should nevertheless be reviewed against the operational requirement that child-process failures must be surfaced to the manager: suppression is acceptable only for secondary cleanup failures when the primary outcome is already captured or a durable failure state remains observable.

Potential follow-up review items (not classified as stubs):
1. Confirm that the untracked src/job_manager.py, tests/test_mcp_request.py, FEATURE.md, and this manifest are intentionally part of the feature branch and are added/committed.
2. Confirm whether detached.py is intentionally retained as a legacy path or should be removed/documented as superseded.
3. Review broad exception catches in process cleanup and supervisor failure paths to ensure the original failure and cleanup failure are both observable.
4. Run the repository's declared test and type-check commands before treating this inventory as a passing implementation audit. This manifest records static inspection; it does not claim test execution or runtime verification.

## 6. Working-tree state at inspection

- Current branch: feature/durable-runbash-jobs
- Local HEAD: 78b6306
- Matching remote feature branch: not present in the fetched remote branch list.
- Tracked modified files: README.md, src/index.test.ts, src/readme.md, src/server.py, src/tools/runbash.ts, src/vpc-client.ts.
- Untracked files: FEATURE.md, MANIFEST.md, src/job_manager.py, tests/test_mcp_request.py.
- No source or configuration files were changed as part of preparing this manifest; only MANIFEST.md was written.

