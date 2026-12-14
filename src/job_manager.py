from __future__ import annotations

import argparse
from datetime import datetime, timezone
from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time
import traceback
import threading
import uuid
from typing import Any, Iterator

DEFAULT_DB_PATH = Path(
    os.getenv("RUNBASH_DB_PATH", str(Path.home() / ".local" / "share" / "simple-mcp-server" / "jobs.sqlite3"))
).expanduser()
DEFAULT_JOB_TIMEOUT_SECONDS = float(os.getenv("RUNBASH_JOB_TIMEOUT_SECONDS", "300"))
MAX_OUTPUT_CHARS = int(os.getenv("RUNBASH_MAX_OUTPUT_CHARS", "1000000"))
POLL_INTERVAL_SECONDS = 0.25
SCHEMA_VERSION = 1


def _now() -> str:
    """Return the current UTC timestamp in ISO 8601 format.

Returns:
    The current timezone-aware UTC timestamp as a string."""

    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection and manage its transaction lifecycle.

Args:
    db_path: Filesystem path to the SQLite database.

Yields:
    A configured SQLite connection.

Raises:
    sqlite3.Error: If the database cannot be opened or a transaction fails.

The context commits on normal exit, rolls back on exceptions, and always
closes the connection."""

    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(db_path), timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA synchronous = FULL")
    connection.execute("PRAGMA busy_timeout = 15000")
    try:
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


class JobManager:
    """Transactional SQLite repository and single-attempt job dispatcher."""

    TERMINAL = {"rejected", "succeeded", "failed", "timed_out", "interrupted"}
    TRANSITIONS = {
        "received": {"queued", "rejected", "failed"},
        "queued": {"dispatching", "interrupted"},
        "dispatching": {"running", "failed", "interrupted"},
        "running": {"succeeded", "failed", "timed_out", "interrupted"},
    }

    def __init__(
        self,
        db_path: str | Path = DEFAULT_DB_PATH,
        timeout_seconds: float = DEFAULT_JOB_TIMEOUT_SECONDS,
        *,
        recover: bool = True,
    ) -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than zero")
        if MAX_OUTPUT_CHARS <= 0:
            raise ValueError("RUNBASH_MAX_OUTPUT_CHARS must be greater than zero")
        self.timeout_seconds = timeout_seconds
        self._processes: dict[str, subprocess.Popen[Any]] = {}
        self._initialize()
        if recover:
            self._recover_orphaned_jobs()

    def _initialize(self) -> None:
        """Apply ordered, additive schema migrations without discarding legacy jobs."""
        with _connect(self.db_path) as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("PRAGMA synchronous = FULL")
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("""
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    submitted_input_json TEXT NOT NULL DEFAULT '{}',
                    command TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL CHECK(status IN (
                        'received','queued','dispatching','running','rejected',
                        'succeeded','failed','timed_out','interrupted'
                    )),
                    validation_status TEXT NOT NULL,
                    validation_message TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT,
                    runner_pid INTEGER,
                    process_pid INTEGER,
                    exit_code INTEGER,
                    stdout TEXT NOT NULL DEFAULT '',
                    stderr TEXT NOT NULL DEFAULT '',
                    stdout_truncated INTEGER NOT NULL DEFAULT 0,
                    stderr_truncated INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    current_attempt_no INTEGER,
                    current_attempt_id TEXT,
                    worker_id TEXT,
                    lease_expires_at TEXT,
                    version INTEGER NOT NULL DEFAULT 1 CHECK(version > 0),
                    stdout_bytes INTEGER NOT NULL DEFAULT 0 CHECK(stdout_bytes >= 0),
                    stderr_bytes INTEGER NOT NULL DEFAULT 0 CHECK(stderr_bytes >= 0),
                    error_code TEXT,
                    error_message TEXT
                )
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
            additions = {
                "process_pid": "INTEGER",
                "submitted_input_json": "TEXT NOT NULL DEFAULT '{}'",
                "current_attempt_no": "INTEGER",
                "current_attempt_id": "TEXT",
                "worker_id": "TEXT",
                "lease_expires_at": "TEXT",
                "version": "INTEGER NOT NULL DEFAULT 1",
                "stdout_bytes": "INTEGER NOT NULL DEFAULT 0",
                "stderr_bytes": "INTEGER NOT NULL DEFAULT 0",
                "error_code": "TEXT",
                "error_message": "TEXT",
            }
            for name, declaration in additions.items():
                if name not in columns:
                    db.execute(f"ALTER TABLE jobs ADD COLUMN {name} {declaration}")

            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    migration_id TEXT NOT NULL UNIQUE,
                    applied_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_jobs_status_created ON jobs(status,created_at);
                CREATE TRIGGER IF NOT EXISTS jobs_status_guard_insert
                BEFORE INSERT ON jobs
                WHEN NEW.status NOT IN ('received','queued','dispatching','running','rejected','succeeded','failed','timed_out','interrupted')
                BEGIN SELECT RAISE(ABORT, 'invalid job status'); END;
                CREATE TRIGGER IF NOT EXISTS jobs_status_guard_update
                BEFORE UPDATE OF status ON jobs
                WHEN NEW.status NOT IN ('received','queued','dispatching','running','rejected','succeeded','failed','timed_out','interrupted')
                BEGIN SELECT RAISE(ABORT, 'invalid job status'); END;
                CREATE TRIGGER IF NOT EXISTS jobs_counter_guard
                BEFORE UPDATE OF stdout_bytes,stderr_bytes ON jobs
                WHEN NEW.stdout_bytes < 0 OR NEW.stderr_bytes < 0
                BEGIN SELECT RAISE(ABORT, 'output byte counters cannot be negative'); END;
                CREATE TABLE IF NOT EXISTS job_attempts (
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                    attempt_no INTEGER NOT NULL CHECK(attempt_no > 0),
                    attempt_id TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL CHECK(status IN (
                        'dispatching','running','succeeded','failed','timed_out','interrupted'
                    )),
                    worker_id TEXT NOT NULL,
                    lease_expires_at TEXT,
                    runner_pid INTEGER,
                    process_pid INTEGER,
                    started_at TEXT,
                    finished_at TEXT,
                    exit_code INTEGER,
                    error_code TEXT,
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(job_id, attempt_no),
                    UNIQUE(job_id)
                );
                CREATE TABLE IF NOT EXISTS job_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                    attempt_id TEXT,
                    event_type TEXT NOT NULL,
                    from_status TEXT,
                    to_status TEXT,
                    occurred_at TEXT NOT NULL,
                    details_json TEXT NOT NULL DEFAULT '{}',
                    FOREIGN KEY(attempt_id) REFERENCES job_attempts(attempt_id)
                );
                CREATE INDEX IF NOT EXISTS idx_job_events_job ON job_events(job_id, event_id);
                CREATE TABLE IF NOT EXISTS job_output (
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                    attempt_id TEXT NOT NULL,
                    stream TEXT NOT NULL CHECK(stream IN ('stdout','stderr')),
                    sequence INTEGER NOT NULL CHECK(sequence > 0),
                    captured_at TEXT NOT NULL,
                    data BLOB NOT NULL,
                    byte_count INTEGER NOT NULL CHECK(byte_count >= 0 AND byte_count=length(data)),
                    PRIMARY KEY(job_id, attempt_id, stream, sequence),
                    FOREIGN KEY(job_id) REFERENCES job_attempts(job_id) ON DELETE CASCADE
                );
                CREATE TRIGGER IF NOT EXISTS job_events_no_update
                BEFORE UPDATE ON job_events BEGIN SELECT RAISE(ABORT, 'job_events is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS job_events_no_delete
                BEFORE DELETE ON job_events BEGIN SELECT RAISE(ABORT, 'job_events is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS job_output_no_update
                BEFORE UPDATE ON job_output BEGIN SELECT RAISE(ABORT, 'job_output is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS job_output_no_delete
                BEFORE DELETE ON job_output BEGIN SELECT RAISE(ABORT, 'job_output is append-only'); END;
                COMMIT;
            """)
            # Version 1 records the normalized operational schema. The legacy
            # jobs table is upgraded in place, retaining every existing row.
            db.execute(
                "INSERT OR IGNORE INTO schema_migrations(version,migration_id,applied_at) VALUES(1,?,?)",
                ("normalized-job-store-v1", _now()),
            )
            current_version = db.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] or 0
            if current_version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"Database schema version {current_version} is newer than supported version {SCHEMA_VERSION}."
                )
            # Backfill lifecycle events for records created by the old store.
            existing = db.execute("SELECT COUNT(*) FROM job_events").fetchone()[0]
            if existing == 0:
                for row in db.execute("SELECT job_id,status,created_at FROM jobs"):
                    db.execute(
                        """INSERT INTO job_events(job_id,event_type,to_status,occurred_at,details_json)
                           VALUES(?,?,?,?,?)""",
                        (row["job_id"], "legacy_imported", row["status"], row["created_at"],
                         json.dumps({"source": "legacy_jobs_table"})),
                    )
            db.commit()

    @staticmethod
    def _event(
        db: sqlite3.Connection, job_id: str, event_type: str,
        from_status: str | None, to_status: str | None,
        *, attempt_id: str | None = None, details: dict[str, Any] | None = None,
    ) -> None:
        db.execute(
            """INSERT INTO job_events(job_id,attempt_id,event_type,from_status,to_status,occurred_at,details_json)
               VALUES(?,?,?,?,?,?,?)""",
            (job_id, attempt_id, event_type, from_status, to_status, _now(),
             json.dumps(details or {}, ensure_ascii=False, default=str)),
        )

    def _transition(
        self, job_id: str, to_status: str, *, event_type: str,
        expected_status: str | set[str] | None = None,
        attempt_id: str | None = None, worker_id: str | None = None,
        fields: dict[str, Any] | None = None, details: dict[str, Any] | None = None,
    ) -> bool:
        """Compare-and-swap a job state and append its event in one transaction."""
        fields = dict(fields or {})
        allowed_fields = {
            "message", "started_at", "finished_at", "runner_pid", "process_pid",
            "exit_code", "stdout", "stderr", "stdout_truncated", "stderr_truncated",
            "error", "error_code", "error_message", "lease_expires_at",
            "worker_id", "current_attempt_no", "current_attempt_id",
        }
        if not set(fields).issubset(allowed_fields):
            raise ValueError("Unsupported lifecycle field")
        with _connect(self.db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            old_status = row["status"]
            expected = ({expected_status} if isinstance(expected_status, str) else expected_status)
            if expected is not None and old_status not in expected:
                return False
            if old_status in self.TERMINAL:
                return False
            if to_status != old_status and to_status not in self.TRANSITIONS.get(old_status, set()):
                raise ValueError(f"Illegal job transition: {old_status} -> {to_status}")
            if attempt_id is not None:
                if row["current_attempt_id"] != attempt_id or row["worker_id"] != worker_id:
                    return False
            fields.update(status=to_status, updated_at=_now())
            fields["version"] = int(row["version"]) + 1
            assignments = ", ".join(f"{key}=?" for key in fields)
            cursor = db.execute(
                f"UPDATE jobs SET {assignments} WHERE job_id=? AND version=? AND status=?",
                list(fields.values()) + [job_id, row["version"], old_status],
            )
            if cursor.rowcount != 1:
                return False
            self._event(
                db, job_id, event_type, old_status, to_status,
                attempt_id=attempt_id, details=details,
            )
            db.commit()
            return True

    def _recover_orphaned_jobs(self) -> None:
        """Mark ambiguous in-flight work interrupted; never redispatch it."""
        with _connect(self.db_path) as db:
            queued = [row["job_id"] for row in db.execute(
                "SELECT job_id FROM jobs WHERE status='queued' ORDER BY created_at,job_id"
            )]
            rows = db.execute(
                """SELECT job_id,runner_pid,process_pid,current_attempt_id,worker_id,status,lease_expires_at
                   FROM jobs WHERE status IN ('dispatching','running')"""
            ).fetchall()
        for queued_job_id in queued:
            # No attempt exists yet; claiming this queue entry is its first
            # dispatch, not a retry of an ambiguous execution.
            self.dispatch(str(queued_job_id))
        for row in rows:
            pid = row["runner_pid"]
            alive = False
            if isinstance(pid, int) and pid > 0:
                try:
                    os.kill(pid, 0)
                    alive = True
                except OSError:
                    alive = False
            lease_expired = False
            lease_value = row["lease_expires_at"]
            if lease_value:
                try:
                    lease_expired = datetime.fromisoformat(lease_value) <= datetime.now(timezone.utc)
                except (TypeError, ValueError):
                    lease_expired = True
            # A dispatching row with no runner PID and a live lease may be in
            # the short interval between the SQL claim and Popen/PID recording.
            # Do not let a second server instance interrupt that launch window.
            ownership_lost = lease_expired or (pid is not None and not alive) or (
                not lease_value and not alive
            )
            if ownership_lost:
                child_pid = row["process_pid"]
                if isinstance(child_pid, int) and child_pid > 0 and os.name != "nt":
                    try:
                        os.killpg(child_pid, signal.SIGKILL)
                    except OSError:
                        pass
                attempt_id = row["current_attempt_id"]
                worker_id = row["worker_id"]
                if attempt_id and worker_id:
                    self._finish_attempt(
                        str(row["job_id"]), str(attempt_id), str(worker_id),
                        "interrupted", "Supervisor ownership was lost during recovery.",
                        error_code="worker_lost",
                    )
                else:
                    # Legacy rows predate attempt tokens. Preserve them and
                    # record an explicit interruption rather than leaving an
                    # unowned running/dispatching record indefinitely.
                    self._transition(
                        str(row["job_id"]), "interrupted",
                        event_type="recovery_interrupted",
                        expected_status={"dispatching", "running"},
                        fields={
                            "message": "Legacy job had no recoverable attempt owner.",
                            "finished_at": _now(),
                            "error_code": "legacy_worker_lost",
                            "error_message": "No attempt ownership token was present.",
                        },
                    )

    def create_submission(self, submitted_input: Any) -> dict[str, Any]:
        """Commit a received job row and accepted event before validation."""
        job_id, now = uuid.uuid4().hex, _now()
        serialized = json.dumps(submitted_input, ensure_ascii=False, default=str)
        command = submitted_input.get("$", "") if isinstance(submitted_input, dict) else ""
        if not isinstance(command, str):
            command = ""
        with _connect(self.db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """INSERT INTO jobs(job_id,submitted_input_json,command,status,validation_status,
                   validation_message,message,created_at,updated_at)
                   VALUES(?,?,?,'received','pending','Validation has not started.',
                   'Submission received; validation pending.',?,?)""",
                (job_id, serialized, command, now, now),
            )
            self._event(db, job_id, "received", None, "received", details={"input_recorded": True})
            db.commit()
        return self.get(job_id)  # type: ignore[return-value]

    def record_validation(self, job_id: str, validation: dict[str, Any]) -> dict[str, Any]:
        """Persist validation and its event atomically against the received row."""
        valid = bool(validation.get("valid"))
        target = "queued" if valid else "rejected"
        message = "Job accepted and queued." if valid else str(validation.get("message") or "Input rejected.")
        error = validation.get("error")
        fields = {
            "message": message,
            "error": json.dumps(error, ensure_ascii=False) if error is not None else None,
            "error_code": (error or {}).get("code") if isinstance(error, dict) else None,
            "error_message": (error or {}).get("message") if isinstance(error, dict) else None,
        }
        with _connect(self.db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status,version FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            if row["status"] != "received":
                raise ValueError(f"Validation can only be recorded for received jobs: {row['status']}")
            fields.update(
                command=(validation.get("command") or "") if valid else "",
                validation_status=str(validation.get("status", "failure")),
                validation_message=str(validation.get("message") or "Validation returned no message."),
                status=target, updated_at=_now(), version=int(row["version"]) + 1,
            )
            assignments = ",".join(f"{key}=?" for key in fields)
            cursor = db.execute(
                f"UPDATE jobs SET {assignments} WHERE job_id=? AND version=?",
                list(fields.values()) + [job_id, row["version"]],
            )
            if cursor.rowcount != 1:
                raise RuntimeError(f"Validation compare-and-swap failed for job {job_id}")
            self._event(
                db, job_id, "validated" if valid else "rejected",
                "received", target, details={"validation_status": validation.get("status"),
                "validation_message": validation.get("message"), "error": error},
            )
            db.commit()
        return self.get(job_id)  # type: ignore[return-value]

    def dispatch(self, job_id: str) -> dict[str, Any]:
        """Atomically create the sole attempt and claim queued before process launch."""
        attempt_id, worker_id, now = uuid.uuid4().hex, uuid.uuid4().hex, _now()
        lease = datetime.fromtimestamp(
            datetime.now(timezone.utc).timestamp() + self.timeout_seconds + 60,
            timezone.utc,
        ).isoformat()
        with _connect(self.db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status,version FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            if row["status"] != "queued":
                db.commit()
                return self.get(job_id)  # type: ignore[return-value]
            db.execute(
                """INSERT INTO job_attempts(job_id,attempt_no,attempt_id,status,worker_id,
                   lease_expires_at,created_at,updated_at)
                   VALUES(?,1,?,'dispatching',?,?,?,?)""",
                (job_id, attempt_id, worker_id, lease, now, now),
            )
            claimed = db.execute(
                """UPDATE jobs SET status='dispatching',current_attempt_no=1,current_attempt_id=?,
                   worker_id=?,lease_expires_at=?,message=?,updated_at=?,version=version+1
                   WHERE job_id=? AND status='queued' AND version=?""",
                (attempt_id, worker_id, lease, "Dispatcher claimed the sole execution attempt.", now,
                 job_id, row["version"]),
            )
            if claimed.rowcount != 1:
                raise RuntimeError(f"Dispatch claim compare-and-swap failed for job {job_id}")
            self._event(db, job_id, "claimed", "queued", "dispatching", attempt_id=attempt_id,
                        details={"attempt_no": 1, "worker_id": worker_id})
            db.commit()

        runner = Path(__file__).resolve()
        env = os.environ.copy()
        env["RUNBASH_DB_PATH"] = str(self.db_path)
        env["RUNBASH_JOB_TIMEOUT_SECONDS"] = str(self.timeout_seconds)
        process: subprocess.Popen[Any] | None = None
        try:
            process = subprocess.Popen(
                [sys.executable, str(runner), "--worker", job_id, "--attempt-id", attempt_id,
                 "--worker-id", worker_id],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                cwd=str(runner.parent.parent), env=env,
                start_new_session=(os.name != "nt"), close_fds=True,
            )
            self._processes[job_id] = process
            ownership_recorded = self.update_attempt(
                job_id, attempt_id, worker_id, runner_pid=process.pid
            )
            if not ownership_recorded and process.poll() is None:
                if os.name != "nt":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
                process.wait(timeout=2)
        except Exception as exc:
            if process is not None and process.poll() is None:
                try:
                    if os.name != "nt":
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                    process.wait(timeout=2)
                except Exception:
                    pass
            self._finish_attempt(
                job_id, attempt_id, worker_id, "failed", "Job runner could not be launched.",
                error_code="runner_launch_failure", error_message=f"{type(exc).__name__}: {exc}",
            )
        return self.get(job_id)  # type: ignore[return-value]

    def _finish_attempt(
        self, job_id: str, attempt_id: str, worker_id: str, status: str, message: str,
        *, exit_code: int | None = None, error_code: str | None = None,
        error_message: str | None = None, stdout: str | None = None, stderr: str | None = None,
        stdout_truncated: bool | None = None, stderr_truncated: bool | None = None,
    ) -> bool:
        """Commit terminal job and attempt states plus event as one transaction."""
        if status not in {"succeeded", "failed", "timed_out", "interrupted"}:
            raise ValueError("Invalid terminal attempt status")
        with _connect(self.db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            if row["current_attempt_id"] != attempt_id or row["worker_id"] != worker_id:
                return False
            if row["status"] in self.TERMINAL:
                return False
            if status not in self.TRANSITIONS.get(row["status"], set()):
                raise ValueError(f"Illegal terminal transition: {row['status']} -> {status}")
            now = _now()
            assignments = {
                "status": status, "message": message, "finished_at": now, "updated_at": now,
                "exit_code": exit_code, "error_code": error_code, "error_message": error_message,
                "error": json.dumps({"code": error_code, "message": error_message}, ensure_ascii=False)
                         if error_code or error_message else None,
                "version": int(row["version"]) + 1,
            }
            if stdout is not None: assignments["stdout"] = stdout
            if stderr is not None: assignments["stderr"] = stderr
            if stdout_truncated is not None: assignments["stdout_truncated"] = int(stdout_truncated)
            if stderr_truncated is not None: assignments["stderr_truncated"] = int(stderr_truncated)
            job_update = db.execute(
                f"UPDATE jobs SET {','.join(k+'=?' for k in assignments)} WHERE job_id=? AND version=?",
                list(assignments.values()) + [job_id, row["version"]],
            )
            if job_update.rowcount != 1:
                raise RuntimeError(f"Job terminal compare-and-swap failed for {job_id}")
            attempt_update = db.execute(
                """UPDATE job_attempts SET status=?,finished_at=?,updated_at=?,exit_code=?,
                   error_code=?,error_message=? WHERE job_id=? AND attempt_id=? AND worker_id=?""",
                (status, now, now, exit_code, error_code, error_message, job_id, attempt_id, worker_id),
            )
            if attempt_update.rowcount != 1:
                raise RuntimeError(f"Attempt ownership record missing for job {job_id}")
            self._event(
                db, job_id, "completed" if status == "succeeded" else status,
                row["status"], status, attempt_id=attempt_id,
                details={"exit_code": exit_code, "error_code": error_code, "error_message": error_message},
            )
            db.commit()
            return True

    def update_attempt(
        self, job_id: str, attempt_id: str, worker_id: str, **fields: Any
    ) -> bool:
        """Update nonterminal attempt metadata only for its current owner."""
        allowed = {"runner_pid", "process_pid", "lease_expires_at", "started_at"}
        if not set(fields).issubset(allowed):
            raise ValueError("Unsupported attempt field")
        with _connect(self.db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None or row["current_attempt_id"] != attempt_id or row["worker_id"] != worker_id:
                return False
            if row["status"] in self.TERMINAL:
                return False
            now = _now()
            if "runner_pid" in fields:
                db.execute("UPDATE jobs SET runner_pid=? WHERE job_id=?", (fields["runner_pid"], job_id))
            if "process_pid" in fields:
                db.execute("UPDATE jobs SET process_pid=? WHERE job_id=?", (fields["process_pid"], job_id))
            if "started_at" in fields:
                db.execute("UPDATE jobs SET started_at=? WHERE job_id=?", (fields["started_at"], job_id))
            if "lease_expires_at" in fields:
                db.execute("UPDATE jobs SET lease_expires_at=? WHERE job_id=?", (fields["lease_expires_at"], job_id))
            db.execute("UPDATE jobs SET updated_at=?,version=version+1 WHERE job_id=?", (now, job_id))
            attempt_update = db.execute(
                f"UPDATE job_attempts SET {','.join(k+'=?' for k in fields)},updated_at=? WHERE job_id=? AND attempt_id=? AND worker_id=?",
                list(fields.values()) + [now, job_id, attempt_id, worker_id],
            )
            if attempt_update.rowcount != 1:
                raise RuntimeError(f"Attempt ownership record missing for job {job_id}")
            self._event(db, job_id, "attempt_metadata_updated", row["status"], row["status"],
                        attempt_id=attempt_id, details=fields)
            db.commit()
            return True

    def start_attempt(self, job_id: str, attempt_id: str, worker_id: str) -> bool:
        """Atomically transition both canonical job and attempt to running."""
        with _connect(self.db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            if (row["status"] != "dispatching" or row["current_attempt_id"] != attempt_id
                    or row["worker_id"] != worker_id):
                return False
            now = _now()
            job_update = db.execute(
                """UPDATE jobs SET status='running',message=?,started_at=?,updated_at=?,
                   version=version+1 WHERE job_id=? AND version=? AND status='dispatching'""",
                ("Bash process is running.", now, now, job_id, row["version"]),
            )
            if job_update.rowcount != 1:
                return False
            attempt_update = db.execute(
                """UPDATE job_attempts SET status='running',started_at=?,updated_at=?
                   WHERE job_id=? AND attempt_id=? AND worker_id=?""",
                (now, now, job_id, attempt_id, worker_id),
            )
            if attempt_update.rowcount != 1:
                raise RuntimeError(f"Attempt ownership record missing for job {job_id}")
            self._event(db, job_id, "started", "dispatching", "running", attempt_id=attempt_id)
            db.commit()
            return True

    def renew_lease(self, job_id: str, attempt_id: str, worker_id: str) -> bool:
        """Renew the current attempt lease without changing lifecycle status."""
        deadline = datetime.fromtimestamp(
            datetime.now(timezone.utc).timestamp() + self.timeout_seconds + 60,
            timezone.utc,
        ).isoformat()
        now = _now()
        with _connect(self.db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status,current_attempt_id,worker_id FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if (row is None or row["status"] not in {"dispatching", "running"}
                    or row["current_attempt_id"] != attempt_id or row["worker_id"] != worker_id):
                return False
            db.execute(
                """UPDATE jobs SET lease_expires_at=?,updated_at=?,version=version+1
                   WHERE job_id=? AND current_attempt_id=? AND worker_id=?""",
                (deadline, now, job_id, attempt_id, worker_id),
            )
            attempt_update = db.execute(
                """UPDATE job_attempts SET lease_expires_at=?,updated_at=?
                   WHERE job_id=? AND attempt_id=? AND worker_id=?""",
                (deadline, now, job_id, attempt_id, worker_id),
            )
            if attempt_update.rowcount != 1:
                raise RuntimeError(f"Attempt ownership record missing for job {job_id}")
            db.commit()
            return True

    def append_output(
        self, job_id: str, attempt_id: str, worker_id: str, stream: str, data: bytes,
        *, observed_bytes: int | None = None, truncated: bool = False,
    ) -> bool:
        """Append one bounded immutable output segment and update counters atomically."""
        if stream not in {"stdout", "stderr"}:
            raise ValueError("stream must be stdout or stderr")
        with _connect(self.db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None or row["current_attempt_id"] != attempt_id or row["worker_id"] != worker_id:
                return False
            if row["status"] not in {"dispatching", "running"}:
                return False
            count_field = "stdout_bytes" if stream == "stdout" else "stderr_bytes"
            trunc_field = "stdout_truncated" if stream == "stdout" else "stderr_truncated"
            text_field = stream
            prior = int(row[count_field])
            # Total observed bytes are counted even when retention is capped.
            observed = max(prior + len(data), observed_bytes or 0)
            retained_before = db.execute(
                "SELECT COALESCE(SUM(byte_count),0) FROM job_output WHERE job_id=? AND attempt_id=? AND stream=?",
                (job_id, attempt_id, stream),
            ).fetchone()[0]
            remaining = max(0, MAX_OUTPUT_CHARS - int(retained_before))
            retained = data[:remaining]
            truncated = int(bool(row[trunc_field]) or truncated or len(retained) < len(data))
            seq = None
            if retained:
                seq = db.execute(
                    "SELECT COALESCE(MAX(sequence),0)+1 FROM job_output WHERE job_id=? AND attempt_id=? AND stream=?",
                    (job_id, attempt_id, stream),
                ).fetchone()[0]
                db.execute(
                    """INSERT INTO job_output(job_id,attempt_id,stream,sequence,captured_at,data,byte_count)
                       VALUES(?,?,?,?,?,?,?)""",
                    (job_id, attempt_id, stream, seq, _now(), sqlite3.Binary(retained), len(retained)),
                )
            pieces = db.execute(
                "SELECT data FROM job_output WHERE job_id=? AND attempt_id=? AND stream=? ORDER BY sequence",
                (job_id, attempt_id, stream),
            ).fetchall()
            decoded = b"".join(bytes(piece["data"]) for piece in pieces).decode("utf-8", errors="replace")
            output_update = db.execute(
                f"UPDATE jobs SET {count_field}=?,{trunc_field}=?,{text_field}=?,updated_at=?,version=version+1 WHERE job_id=?",
                (observed, truncated, decoded, _now(), job_id),
            )
            if output_update.rowcount != 1:
                raise RuntimeError(f"Output update lost its job row: {job_id}")
            self._event(
                db, job_id, "output_updated", row["status"], row["status"],
                attempt_id=attempt_id,
                details={"stream": stream, "sequence": seq, "retained_bytes": len(retained),
                         "observed_bytes": observed, "truncated": bool(truncated)},
            )
            db.commit()
            return True

    def get(self, job_id: str) -> dict[str, Any] | None:
        """Read canonical job state and reconstruct retained output from segments."""
        with _connect(self.db_path) as db:
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                return None
            result = dict(row)
            result["attempts"] = [
                dict(item) for item in db.execute(
                    "SELECT * FROM job_attempts WHERE job_id=? ORDER BY attempt_no", (job_id,)
                )
            ]
            result["events"] = [
                dict(item) for item in db.execute(
                    "SELECT * FROM job_events WHERE job_id=? ORDER BY event_id", (job_id,)
                )
            ]
        process = self._processes.get(job_id)
        if process is not None and process.poll() is not None:
            self._processes.pop(job_id, None)
        return result

    def get_attempts(self, job_id: str) -> list[dict[str, Any]]:
        with _connect(self.db_path) as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM job_attempts WHERE job_id=? ORDER BY attempt_no", (job_id,)
            )]

    def get_events(self, job_id: str, *, after_event_id: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        if limit < 1 or limit > 5000:
            raise ValueError("limit must be between 1 and 5000")
        with _connect(self.db_path) as db:
            return [dict(row) for row in db.execute(
                """SELECT * FROM job_events WHERE job_id=? AND event_id>?
                   ORDER BY event_id LIMIT ?""", (job_id, after_event_id, limit)
            )]

    def get_output(self, job_id: str, *, stream: str | None = None) -> dict[str, Any]:
        if stream not in {None, "stdout", "stderr"}:
            raise ValueError("stream must be stdout, stderr, or None")
        with _connect(self.db_path) as db:
            params: list[Any] = [job_id]
            clause = ""
            if stream:
                clause = " AND stream=?"
                params.append(stream)
            rows = db.execute(
                f"""SELECT stream,data FROM job_output WHERE job_id=?{clause}
                    ORDER BY attempt_id,stream,sequence""", params
            ).fetchall()
            grouped = {"stdout": bytearray(), "stderr": bytearray()}
            for row in rows:
                grouped[row["stream"]].extend(bytes(row["data"]))
            legacy = db.execute(
                "SELECT stdout,stderr FROM jobs WHERE job_id=?", (job_id,)
            ).fetchone()
            if not rows and legacy is not None:
                grouped["stdout"].extend(str(legacy["stdout"]).encode("utf-8"))
                grouped["stderr"].extend(str(legacy["stderr"]).encode("utf-8"))
        return {key: bytes(value).decode("utf-8", errors="replace") for key, value in grouped.items()
                if stream is None or key == stream}

    def list_jobs(
        self, *, statuses: list[str] | None = None, limit: int = 100, before: str | None = None
    ) -> list[dict[str, Any]]:
        if limit < 1 or limit > 1000:
            raise ValueError("limit must be between 1 and 1000")
        query = "SELECT job_id FROM jobs"
        clauses: list[str] = []
        params: list[Any] = []
        if statuses:
            unknown = set(statuses) - (self.TERMINAL | {"received", "queued", "dispatching", "running"})
            if unknown:
                raise ValueError(f"Unknown job statuses: {sorted(unknown)}")
            clauses.append("status IN (" + ",".join("?" for _ in statuses) + ")")
            params.extend(statuses)
        if before:
            clauses.append("created_at < ?")
            params.append(before)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at DESC,job_id DESC LIMIT ?"
        params.append(limit)
        with _connect(self.db_path) as db:
            return [dict(row) for row in db.execute(query.replace("SELECT job_id", "SELECT *"), params)]

    def database_health(self) -> dict[str, Any]:
        """Return SQLite integrity, foreign-key, schema, and lifecycle diagnostics."""
        with _connect(self.db_path) as db:
            integrity = [row[0] for row in db.execute("PRAGMA integrity_check")]
            foreign_key_violations = [dict(row) for row in db.execute("PRAGMA foreign_key_check")]
            schema_version = db.execute("SELECT COALESCE(MAX(version),0) FROM schema_migrations").fetchone()[0]
            journal_mode = db.execute("PRAGMA journal_mode").fetchone()[0]
            synchronous = db.execute("PRAGMA synchronous").fetchone()[0]
            counts = {
                row["status"]: row["count"]
                for row in db.execute("SELECT status,COUNT(*) AS count FROM jobs GROUP BY status")
            }
            totals = {
                "jobs": db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],
                "attempts": db.execute("SELECT COUNT(*) FROM job_attempts").fetchone()[0],
                "events": db.execute("SELECT COUNT(*) FROM job_events").fetchone()[0],
                "output_segments": db.execute("SELECT COUNT(*) FROM job_output").fetchone()[0],
            }
        return {
            "ok": integrity == ["ok"] and not foreign_key_violations,
            "database_path": str(self.db_path),
            "schema_version": schema_version,
            "journal_mode": journal_mode,
            "synchronous": synchronous,
            "integrity_check": integrity,
            "foreign_key_violations": foreign_key_violations,
            "job_counts_by_status": counts,
            "totals": totals,
        }

    def checkpoint(self, mode: str = "PASSIVE") -> dict[str, int]:
        """Run an explicit WAL checkpoint; no job or event records are deleted."""
        normalized = mode.upper()
        if normalized not in {"PASSIVE", "FULL", "RESTART", "TRUNCATE"}:
            raise ValueError("Checkpoint mode must be PASSIVE, FULL, RESTART, or TRUNCATE")
        with _connect(self.db_path) as db:
            row = db.execute(f"PRAGMA wal_checkpoint({normalized})").fetchone()
        return {"busy": int(row[0]), "log_frames": int(row[1]), "checkpointed_frames": int(row[2])}

    def submit(self, command: str, validation: dict[str, Any]) -> dict[str, Any]:
        record = self.create_submission({"$": command})
        record = self.record_validation(record["job_id"], validation)
        if validation.get("valid"):
            record = self.dispatch(record["job_id"])
        return record



def _drain_output(stream: Any, buffer: bytearray, state: dict[str, bool], lock: threading.Lock) -> None:
    """Drain a subprocess pipe while retaining a bounded output prefix.

Args:
    stream: Binary subprocess output stream to read.
    buffer: Byte buffer that stores the retained output prefix.
    state: Mutable state containing the stream truncation flag.
    lock: Lock protecting shared buffer and state access.

The stream is closed when draining finishes. Read failures mark the output
as truncated so the worker can still persist the captured prefix."""
    try:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            with lock:
                state["observed"] = int(state.get("observed", 0)) + len(chunk)
                remaining = MAX_OUTPUT_CHARS - len(buffer)
                if remaining > 0:
                    buffer.extend(chunk[:remaining])
                if len(chunk) > remaining:
                    state["truncated"] = True
    except Exception:
        with lock:
            state["truncated"] = True
    finally:
        try:
            stream.close()
        except Exception:
            pass


def _output_snapshot(buffer: bytearray, state: dict[str, bool], lock: threading.Lock) -> tuple[str, bool]:
    """Take a thread-safe snapshot of captured subprocess output.

Args:
    buffer: Byte buffer containing captured output.
    state: Mutable state containing the truncation flag.
    lock: Lock protecting the buffer and state.

Returns:
    A pair containing decoded UTF-8 output and its truncation flag. Invalid
    UTF-8 sequences are replaced rather than raising a decoding exception."""

    with lock:
        raw = bytes(buffer)
        truncated = state["truncated"]
    return raw.decode("utf-8", errors="replace"), truncated


def _worker(job_id: str, attempt_id: str, worker_id: str) -> int:
    """Execute one owned attempt; all durable writes go through JobManager APIs."""
    db_path = Path(os.environ["RUNBASH_DB_PATH"]).resolve()
    timeout = float(os.environ.get("RUNBASH_JOB_TIMEOUT_SECONDS", "300"))
    manager = JobManager(db_path, timeout, recover=False)
    started_at = _now()
    stdout_buffer = bytearray()
    stderr_buffer = bytearray()
    stdout_state = {"truncated": False, "observed": 0}
    stderr_state = {"truncated": False, "observed": 0}
    output_lock = threading.Lock()
    process: subprocess.Popen[Any] | None = None
    persisted = {"stdout": 0, "stderr": 0}
    progress = {
        "stdout_observed": 0, "stderr_observed": 0,
        "stdout_truncated": False, "stderr_truncated": False,
    }

    def persist_output() -> tuple[str, bool, str, bool]:
        stdout, stdout_cut = _output_snapshot(stdout_buffer, stdout_state, output_lock)
        stderr, stderr_cut = _output_snapshot(stderr_buffer, stderr_state, output_lock)
        with output_lock:
            stdout_raw = bytes(stdout_buffer)
            stderr_raw = bytes(stderr_buffer)
            stdout_observed = int(stdout_state["observed"])
            stderr_observed = int(stderr_state["observed"])
        if (len(stdout_raw) > persisted["stdout"]
                or stdout_observed != progress["stdout_observed"]
                or stdout_cut != progress["stdout_truncated"]):
            delta = stdout_raw[persisted["stdout"]:]
            manager.append_output(
                job_id, attempt_id, worker_id, "stdout", delta,
                observed_bytes=stdout_observed, truncated=stdout_cut,
            )
            persisted["stdout"] = len(stdout_raw)
            progress["stdout_observed"] = stdout_observed
            progress["stdout_truncated"] = stdout_cut
        if (len(stderr_raw) > persisted["stderr"]
                or stderr_observed != progress["stderr_observed"]
                or stderr_cut != progress["stderr_truncated"]):
            delta = stderr_raw[persisted["stderr"]:]
            manager.append_output(
                job_id, attempt_id, worker_id, "stderr", delta,
                observed_bytes=stderr_observed, truncated=stderr_cut,
            )
            persisted["stderr"] = len(stderr_raw)
            progress["stderr_observed"] = stderr_observed
            progress["stderr_truncated"] = stderr_cut
        return stdout, stdout_cut, stderr, stderr_cut

    try:
        with _connect(db_path) as db:
            row = db.execute(
                """SELECT j.command,j.current_attempt_id,j.worker_id,j.status
                   FROM jobs j WHERE j.job_id=?""", (job_id,)
            ).fetchone()
        if row is None:
            return 2
        if row["current_attempt_id"] != attempt_id or row["worker_id"] != worker_id:
            return 3
        if row["status"] != "dispatching":
            return 4
        command = str(row["command"])
        if not manager.start_attempt(job_id, attempt_id, worker_id):
            return 5
        manager.update_attempt(job_id, attempt_id, worker_id, runner_pid=os.getpid(), started_at=started_at)

        process = subprocess.Popen(
            ["bash", "-c", command],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=(os.name != "nt"),
        )
        manager.update_attempt(job_id, attempt_id, worker_id, process_pid=process.pid)
        stdout_thread = threading.Thread(
            target=_drain_output, args=(process.stdout, stdout_buffer, stdout_state, output_lock), daemon=True
        )
        stderr_thread = threading.Thread(
            target=_drain_output, args=(process.stderr, stderr_buffer, stderr_state, output_lock), daemon=True
        )
        stdout_thread.start()
        stderr_thread.start()
        deadline = time.monotonic() + timeout
        timed_out = False
        while process.poll() is None:
            if not manager.renew_lease(job_id, attempt_id, worker_id):
                raise RuntimeError("Attempt lease ownership was lost.")
            persist_output()
            if time.monotonic() >= deadline:
                timed_out = True
                if os.name != "nt":
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    process.kill()
                break
            time.sleep(POLL_INTERVAL_SECONDS)

        exit_code = process.wait()
        stdout_thread.join(timeout=2)
        stderr_thread.join(timeout=2)
        stdout, stdout_cut, stderr, stderr_cut = persist_output()
        status = "timed_out" if timed_out else ("succeeded" if exit_code == 0 else "failed")
        manager._finish_attempt(
            job_id, attempt_id, worker_id, status,
            "Bash command timed out." if timed_out else
            "Bash command completed successfully." if exit_code == 0 else
            "Bash command exited unsuccessfully.",
            exit_code=124 if timed_out else exit_code,
            stdout=stdout, stderr=stderr,
            stdout_truncated=stdout_cut, stderr_truncated=stderr_cut,
            error_code="command_timeout" if timed_out else
            ("command_exit_nonzero" if exit_code != 0 else None),
            error_message="Bash execution exceeded its configured deadline." if timed_out else
            (f"Bash exited with code {exit_code}." if exit_code != 0 else None),
        )
        return 0
    except BaseException as exc:
        if process is not None and process.poll() is None:
            try:
                if os.name != "nt":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
                process.wait(timeout=2)
            except Exception:
                pass
        try:
            stdout, stdout_cut, stderr, stderr_cut = persist_output()
            manager._finish_attempt(
                job_id, attempt_id, worker_id, "failed", "Detached job supervisor failed.",
                stdout=stdout, stderr=stderr, stdout_truncated=stdout_cut,
                stderr_truncated=stderr_cut, error_code="supervisor_failure",
                error_message=f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}",
            )
        except Exception:
            # If SQLite itself is unavailable, the persisted nonterminal state
            # remains visible for recovery; the worker never fabricates success.
            pass
        return 1


def main() -> int:
    """Run the detached job worker command-line entry point.

Returns:
    The worker exit status. Argument errors are reported by argparse."""

    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", metavar="JOB_ID")
    parser.add_argument("--attempt-id", required=False)
    parser.add_argument("--worker-id", required=False)
    args = parser.parse_args()
    if args.worker and args.attempt_id and args.worker_id:
        return _worker(args.worker, args.attempt_id, args.worker_id)
    parser.error("--worker JOB_ID --attempt-id TOKEN --worker-id TOKEN are required")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
