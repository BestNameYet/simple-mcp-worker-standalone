# Simple MCP Jobs SQLite Quick Reference

Live database (WSL2 view): `/mnt/c/Users/samue/.local/share/simple-mcp-server/jobs.sqlite3`
Windows path: `C:\Users\samue\.local\share\simple-mcp-server\jobs.sqlite3`
Stale copy (do not use): `/home/samue/.local/share/simple-mcp-server/jobs.sqlite3`

Always open in read-only mode (`mode=ro`) when querying the live DB. For full column definitions, status enums, event types, and diagnostic recipes, see [sqlite_jobs_definitions.md](sqlite_jobs_definitions.md).

## 1. MCP Single-Job Lookup (No SQL)

Submit as a plain `runbash` call (do NOT prefix with `child ` or chain with `&&`):

```text
jobs <job_id>
```

## 2. Export Live DB Variable in WSL2

```bash
DB="/mnt/c/Users/samue/.local/share/simple-mcp-server/jobs.sqlite3"
```

## 3. List Recent Jobs (All Statuses)

```bash
python3 - << 'PY'
import sqlite3
con = sqlite3.connect("file:/mnt/c/Users/samue/.local/share/simple-mcp-server/jobs.sqlite3?mode=ro", uri=True)
for row in con.execute("SELECT job_id, status, exit_code, created_at, substr(command,1,60) FROM jobs ORDER BY created_at DESC LIMIT 20"):
    print(" | ".join(str(x) for x in row))
PY
```

## 4. Count Jobs by Status

```bash
python3 - << 'PY'
import sqlite3
con = sqlite3.connect("file:/mnt/c/Users/samue/.local/share/simple-mcp-server/jobs.sqlite3?mode=ro", uri=True)
for st, n in con.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status ORDER BY COUNT(*) DESC"):
    print(f"{st:12s} {n}")
PY
```

## 5. Find All Failed, Timed-Out, or Active Jobs

```bash
python3 - << 'PY'
import sqlite3
con = sqlite3.connect("file:/mnt/c/Users/samue/.local/share/simple-mcp-server/jobs.sqlite3?mode=ro", uri=True)
q = "SELECT job_id, status, exit_code, error_code, created_at, substr(command,1,50) FROM jobs WHERE status IN ('failed','timed_out','interrupted','dispatching','running','queued') ORDER BY created_at DESC LIMIT 25"
for row in con.execute(q):
    print(" | ".join(str(x) for x in row))
PY
```

## 6. Inspect One Job's Output and Events

Replace `<JOB_ID>` with the target hex ID:

```bash
python3 - << 'PY'
import sqlite3
jid = "<JOB_ID>"
con = sqlite3.connect("file:/mnt/c/Users/samue/.local/share/simple-mcp-server/jobs.sqlite3?mode=ro", uri=True)
con.row_factory = sqlite3.Row
job = dict(con.execute("SELECT job_id, status, exit_code, stdout_truncated, stderr_truncated, stdout, stderr FROM jobs WHERE job_id=?", (jid,)).fetchone())
print("STATUS:", job["status"], "EXIT:", job["exit_code"])
print("STDOUT:\n" + job["stdout"][:2000])
print("STDERR:\n" + job["stderr"][:2000])
for ev in con.execute("SELECT event_type, from_status, to_status, occurred_at FROM job_events WHERE job_id=? ORDER BY event_id", (jid,)):
    print("EVENT:", tuple(ev))
PY
```

## 7. Search Jobs by Command Text

```bash
python3 - << 'PY'
import sqlite3
term = "%search_term%"
con = sqlite3.connect("file:/mnt/c/Users/samue/.local/share/simple-mcp-server/jobs.sqlite3?mode=ro", uri=True)
for row in con.execute("SELECT job_id, status, created_at, substr(command,1,70) FROM jobs WHERE command LIKE ? ORDER BY created_at DESC LIMIT 20", (term,)):
    print(" | ".join(str(x) for x in row))
PY
```

## 8. Companion Reference

- Definitions, full schema, status/event enums, and appendices: [sqlite_jobs_definitions.md](sqlite_jobs_definitions.md)
