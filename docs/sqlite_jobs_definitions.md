# Simple MCP Jobs SQLite Definitions and Appendices

Companion reference to [sqlite_jobs_quickref.md](sqlite_jobs_quickref.md). All table definitions, `CHECK` constraints, status enums, and row counts below reflect the live database verified on **2026-12-19**:

- WSL2 path: `/mnt/c/Users/samue/.local/share/simple-mcp-server/jobs.sqlite3`
- Windows path: `C:\Users\samue\.local\share\simple-mcp-server\jobs.sqlite3`
- Stale WSL2 copy (avoid): `/home/samue/.local/share/simple-mcp-server/jobs.sqlite3`

## 1. Schema Definitions

### 1.1 Table `jobs`

Primary record for every durable `runbash` submission. Rejected submissions are inserted before validation finishes so bad inputs remain auditable.

| Column | Type / Constraint | Meaning |
| :--- | :--- | :--- |
| `job_id` | `TEXT PRIMARY KEY` | Hex identifier returned to caller on `submit` |
| `submitted_input_json` | `TEXT NOT NULL DEFAULT '{}'` | Raw JSON arguments object passed to `runbash` |
| `command` | `TEXT NOT NULL DEFAULT ''` | Validated Bash command string from `$` |
| `status` | `TEXT NOT NULL CHECK(...)` | Lifecycle state (see Section 2) |
| `validation_status` | `TEXT NOT NULL` | Validation outcome (`success`, `failure`, `error`) |
| `validation_message` | `TEXT NOT NULL` | Human-readable validation result message |
| `message` | `TEXT NOT NULL` | Latest human-readable job status message |
| `created_at` | `TEXT NOT NULL` | ISO-8601 UTC submission timestamp |
| `updated_at` | `TEXT NOT NULL` | ISO-8601 UTC timestamp of latest row update |
| `started_at` | `TEXT` | ISO-8601 UTC execution start timestamp |
| `finished_at` | `TEXT` | ISO-8601 UTC terminal completion timestamp |
| `runner_pid` | `INTEGER` | PID of the detached runner wrapper process |
| `process_pid` | `INTEGER` | PID of the executed shell process |
| `exit_code` | `INTEGER` | Shell exit status (`0` success, `124` timeout) |
| `stdout` | `TEXT NOT NULL DEFAULT ''` | Retained decoded stdout text |
| `stderr` | `TEXT NOT NULL DEFAULT ''` | Retained decoded stderr text |
| `stdout_truncated` | `INTEGER NOT NULL DEFAULT 0` | `1` if stdout exceeded retention cap |
| `stderr_truncated` | `INTEGER NOT NULL DEFAULT 0` | `1` if stderr exceeded retention cap |
| `error` | `TEXT` | Serialized error field when present |
| `current_attempt_no` | `INTEGER` | Active attempt number (starts at `1`) |
| `current_attempt_id` | `TEXT` | Foreign reference to active `job_attempts.attempt_id` |
| `worker_id` | `TEXT` | Identifier of worker holding the lease |
| `lease_expires_at` | `TEXT` | ISO-8601 UTC lease expiration timestamp |
| `version` | `INTEGER NOT NULL DEFAULT 1` | Optimistic concurrency version (`CHECK(version > 0)`) |
| `stdout_bytes` | `INTEGER NOT NULL DEFAULT 0` | Retained stdout byte count (`>= 0`) |
| `stderr_bytes` | `INTEGER NOT NULL DEFAULT 0` | Retained stderr byte count (`>= 0`) |
| `error_code` | `TEXT` | Machine-readable failure code |
| `error_message` | `TEXT` | Human-readable failure description |

### 1.2 Table `job_attempts`

Tracks the execution attempt and worker lease for each job. Enforces `UNIQUE(job_id)` (one sole execution attempt per durable job) and `PRIMARY KEY(job_id, attempt_no)`.

| Column | Type / Constraint | Meaning |
| :--- | :--- | :--- |
| `job_id` | `TEXT NOT NULL FK -> jobs` | Parent job ID (`ON DELETE CASCADE`) |
| `attempt_no` | `INTEGER NOT NULL CHECK(>0)` | Sequential attempt number |
| `attempt_id` | `TEXT NOT NULL UNIQUE` | Unique identifier for this attempt |
| `status` | `TEXT NOT NULL CHECK(...)` | Attempt state (`dispatching`, `running`, `succeeded`, `failed`, `timed_out`, `interrupted`) |
| `worker_id` | `TEXT NOT NULL` | Worker claiming the attempt |
| `lease_expires_at` | `TEXT` | Lease expiry timestamp |
| `runner_pid` | `INTEGER` | Detached runner PID |
| `process_pid` | `INTEGER` | Target command PID |
| `started_at` | `TEXT` | Attempt start timestamp |
| `finished_at` | `TEXT` | Attempt end timestamp |
| `exit_code` | `INTEGER` | Attempt exit code |
| `error_code` | `TEXT` | Attempt failure code |
| `error_message` | `TEXT` | Attempt failure description |
| `created_at` | `TEXT NOT NULL` | Attempt row creation timestamp |
| `updated_at` | `TEXT NOT NULL` | Attempt row update timestamp |

### 1.3 Table `job_events`

Append-only audit log of every state transition and metadata update for a job.

| Column | Type / Constraint | Meaning |
| :--- | :--- | :--- |
| `event_id` | `INTEGER PRIMARY KEY AUTOINCREMENT` | Monotonic event sequence number |
| `job_id` | `TEXT NOT NULL FK -> jobs` | Parent job ID (`ON DELETE CASCADE`) |
| `attempt_id` | `TEXT FK -> job_attempts` | Associated attempt ID (nullable for pre-dispatch events) |
| `event_type` | `TEXT NOT NULL` | Event name (see Section 3) |
| `from_status` | `TEXT` | Prior job status |
| `to_status` | `TEXT` | New job status |
| `occurred_at` | `TEXT NOT NULL` | ISO-8601 UTC event timestamp |
| `details_json` | `TEXT NOT NULL DEFAULT '{}'` | Structured event metadata JSON |

### 1.4 Table `job_output`

Binary chunk store backing captured `stdout` and `stderr` streams. Enforces `byte_count = length(data)` and `sequence > 0`.

| Column | Type / Constraint | Meaning |
| :--- | :--- | :--- |
| `job_id` | `TEXT NOT NULL FK` | Parent job ID (`ON DELETE CASCADE`) |
| `attempt_id` | `TEXT NOT NULL` | Attempt that produced the chunk |
| `stream` | `TEXT NOT NULL CHECK(...)` | `'stdout'` or `'stderr'` |
| `sequence` | `INTEGER NOT NULL CHECK(>0)` | 1-based chunk sequence |
| `captured_at` | `TEXT NOT NULL` | ISO-8601 UTC capture timestamp |
| `data` | `BLOB NOT NULL` | Raw captured output bytes |
| `byte_count` | `INTEGER NOT NULL` | Exact byte length matching `length(data)` |

### 1.5 Table `schema_migrations`

Tracks applied SQLite schema versions.

| Column | Type / Constraint | Meaning |
| :--- | :--- | :--- |
| `version` | `INTEGER PRIMARY KEY` | Migration version number |
| `migration_id` | `TEXT NOT NULL UNIQUE` | Unique migration name |
| `applied_at` | `TEXT NOT NULL` | ISO-8601 UTC application timestamp |

## 2. Job Status Enum (`jobs.status`)

| Status | Terminal? | Definition |
| :--- | :---: | :--- |
| `received` | No | Raw submission committed before validation |
| `queued` | No | Validated and awaiting dispatcher claim |
| `dispatching` | No | Sole execution attempt claimed; runner launching |
| `running` | No | Child command actively executing |
| `rejected` | Yes | Input failed `runbash` argument validation |
| `succeeded` | Yes | Command exited with code `0` |
| `failed` | Yes | Command exited non-zero or failed to launch |
| `timed_out` | Yes | Command exceeded execution timeout |
| `interrupted` | Yes | Process terminated or lost before completion |

Note: `child <command>` executions do **not** create rows in `jobs`, `job_attempts`, `job_events`, or `job_output`. They stream directly over SSE.

## 3. Observed Event Types (`job_events.event_type`)

| Event Type | Purpose | Observed Count (2026-12-19) |
| :--- | :--- | ---: |
| `attempt_metadata_updated` | PID, lease, or attempt metadata persisted | 949 |
| `output_updated` | Stdout/stderr chunk written | 373 |
| `received` | Raw submission durably recorded | 317 |
| `validated` | Argument validation completed | 317 |
| `claimed` | Dispatcher claimed sole execution attempt | 317 |
| `started` | Runner launched command process | 317 |
| `completed` | Command succeeded (`exit_code = 0`) | 245 |
| `failed` | Command failed | 62 |
| `timed_out` | Command hit timeout limit | 9 |
| `interrupted` | Execution interrupted | 1 |

## Appendix A: Live Snapshot Summary (2026-12-19)

| Table / Metric | Live Count |
| :--- | ---: |
| `jobs` | 317 (`succeeded`: 245, `failed`: 62, `timed_out`: 9, `interrupted`: 1) |
| `job_attempts` | 317 |
| `job_events` | 2,907 |
| `job_output` | 349 (`stdout`: 271, `stderr`: 78) |
| `schema_migrations` | 1 |

## Appendix B: Windows vs. WSL2 Path Split

`src/job_manager.py` configures the default DB path as:

```python
DEFAULT_DB_PATH = Path(
    os.getenv("RUNBASH_DB_PATH", str(Path.home() / ".local" / "share" / "simple-mcp-server" / "jobs.sqlite3"))
)
```

Because the active `src/server.py` runs under Windows Python, `Path.home()` resolves to `USERPROFILE` (`C:\Users\samue`), writing live rows to `/mnt/c/Users/samue/.local/share/simple-mcp-server/jobs.sqlite3`. Bash commands executed inside WSL2 resolve `Path.home()` to `/home/samue`, which only contains an older 2-row copy from `2026-12-10`.

To query safely from WSL2 without creating locks or modifying live state, always pass a read-only URI (`file:...?mode=ro`, `uri=True`).

## Appendix C: Diagnostic Query Recipes

### C.1 Find Jobs with Truncated Output

```bash
python3 - << 'PY'
import sqlite3
con = sqlite3.connect("file:/mnt/c/Users/samue/.local/share/simple-mcp-server/jobs.sqlite3?mode=ro", uri=True)
q = "SELECT job_id, status, stdout_bytes, stderr_bytes, stdout_truncated, stderr_truncated FROM jobs WHERE stdout_truncated=1 OR stderr_truncated=1 ORDER BY created_at DESC"
for row in con.execute(q):
    print(" | ".join(str(x) for x in row))
PY
```

### C.2 Inspect Non-Terminal / Potentially Stuck Attempts

```bash
python3 - << 'PY'
import sqlite3
con = sqlite3.connect("file:/mnt/c/Users/samue/.local/share/simple-mcp-server/jobs.sqlite3?mode=ro", uri=True)
q = "SELECT job_id, status, worker_id, lease_expires_at, runner_pid, process_pid FROM job_attempts WHERE status IN ('dispatching','running') ORDER BY created_at DESC"
for row in con.execute(q):
    print(" | ".join(str(x) for x in row))
PY
```

### C.3 Read Raw Output Chunks from `job_output`

```bash
python3 - << 'PY'
import sqlite3
jid = "<JOB_ID>"
con = sqlite3.connect("file:/mnt/c/Users/samue/.local/share/simple-mcp-server/jobs.sqlite3?mode=ro", uri=True)
for stream, seq, nbytes, data in con.execute("SELECT stream, sequence, byte_count, data FROM job_output WHERE job_id=? ORDER BY stream, sequence", (jid,)):
    print(f"--- {stream} chunk {seq} ({nbytes} bytes) ---")
    print(data.decode("utf-8", errors="replace")[:1000])
PY
```

Return to the concise command cheat sheet: [sqlite_jobs_quickref.md](sqlite_jobs_quickref.md).
