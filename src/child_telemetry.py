from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any, Awaitable, Callable

_SCRIPTS_DIR = (
    Path(__file__).resolve().parent.parent
    / "skills"
    / "child-execution-contract"
    / "scripts"
)
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from schema import ChildProcessExecutionContext  # noqa: E402

SQLITE_TRACKED_TABLES = ("jobs", "job_attempts", "job_events", "job_output")


@dataclass
class ChildTelemetryRecord:
    """Mutable per-request telemetry collector for one child execution."""

    request_id: str | int | None = None
    command: str = ""
    uses_vpc_tunnel_binding: bool = True
    uses_backend_mcp_endpoint: bool = False
    accept_header: str | None = None
    sqlite_tables_before: dict[str, int] = field(
        default_factory=lambda: {table: 0 for table in SQLITE_TRACKED_TABLES}
    )
    sqlite_tables_after: dict[str, int] = field(
        default_factory=lambda: {table: 0 for table in SQLITE_TRACKED_TABLES}
    )
    uses_detached_supervisor: bool = False
    spawns_separate_backend_process: bool = False
    process_group_isolated: bool = False
    drains_stdout_stderr_concurrently: bool = False
    stream_output_is_data_only: bool = True
    stdout_stderr_sent_as_sse_events: bool = False
    max_output_cap_bytes: int = 0
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    utf8_replacement_used: bool = False
    output_warning_emitted: bool = True
    manager_owns_response_envelope: bool = True
    event_loop_blocked: bool = False
    outcome_category: str = ""
    sse_ping_count: int = 0
    sse_heartbeat_interval_sec: float | None = None
    sse_final_response_events: int = 0
    stream_cancelled: bool = False
    child_task_cancelled: bool = False
    child_process_cleaned_up: bool = True


_ACTIVE_TELEMETRY: ContextVar[ChildTelemetryRecord | None] = ContextVar(
    "child_telemetry_record", default=None
)


def get_active_telemetry() -> ChildTelemetryRecord | None:
    """Return the active per-request child telemetry collector, if any."""
    return _ACTIVE_TELEMETRY.get()


def snapshot_sqlite_counts(db_path: Path) -> dict[str, int]:
    """Return row counts for tracked SQLite tables without creating missing tables."""
    counts = {table: 0 for table in SQLITE_TRACKED_TABLES}
    if not db_path.exists():
        return counts
    try:
        with sqlite3.connect(str(db_path)) as conn:
            for table in SQLITE_TRACKED_TABLES:
                row = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                    (table,),
                ).fetchone()
                if row is not None:
                    count_row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
                    counts[table] = int(count_row[0]) if count_row else 0
    except sqlite3.Error:
        pass
    return counts


def parse_sse_events(chunks: list[str]) -> list[tuple[str, str]]:
    """Parse raw SSE stream chunks into (event_name, data_text) tuples."""
    buffer = "".join(chunks).replace("\r\n", "\n").replace("\r", "\n")
    events: list[tuple[str, str]] = []
    for raw_event in buffer.split("\n\n"):
        if not raw_event.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in raw_event.split("\n"):
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        events.append((event_name, "\n".join(data_lines)))
    return events


def build_child_execution_context(
    record: ChildTelemetryRecord,
    sse_chunks: list[str] | None = None,
) -> ChildProcessExecutionContext:
    """Build an immutable ChildProcessExecutionContext from collected telemetry."""
    sqlite_created = {
        table: record.sqlite_tables_after.get(table, 0)
        > record.sqlite_tables_before.get(table, 0)
        for table in SQLITE_TRACKED_TABLES
    }

    ping_count = record.sse_ping_count
    final_response_count = record.sse_final_response_events
    leaked_to_sse = record.stdout_stderr_sent_as_sse_events
    request_id = record.request_id

    if sse_chunks is not None:
        parsed_events = parse_sse_events(sse_chunks)
        ping_count = 0
        final_response_count = 0
        for event_name, data_text in parsed_events:
            if event_name == "ping":
                ping_count += 1
                if data_text.strip() != "{}":
                    leaked_to_sse = True
            elif event_name == "response":
                final_response_count += 1
                try:
                    envelope = json.loads(data_text)
                    if isinstance(envelope, dict) and "id" in envelope:
                        request_id = envelope["id"]
                except Exception:
                    leaked_to_sse = True
            else:
                leaked_to_sse = True

    return ChildProcessExecutionContext(
        request_id=request_id,
        command=record.command,
        uses_vpc_tunnel_binding=record.uses_vpc_tunnel_binding,
        uses_backend_mcp_endpoint=record.uses_backend_mcp_endpoint,
        accept_header=record.accept_header,
        sqlite_tables_created=sqlite_created,
        uses_detached_supervisor=record.uses_detached_supervisor,
        spawns_separate_backend_process=record.spawns_separate_backend_process,
        process_group_isolated=record.process_group_isolated,
        drains_stdout_stderr_concurrently=record.drains_stdout_stderr_concurrently,
        stream_output_is_data_only=record.stream_output_is_data_only,
        stdout_stderr_sent_as_sse_events=leaked_to_sse,
        max_output_cap_bytes=record.max_output_cap_bytes,
        stdout_truncated=record.stdout_truncated,
        stderr_truncated=record.stderr_truncated,
        utf8_replacement_used=record.utf8_replacement_used,
        output_warning_emitted=record.output_warning_emitted,
        manager_owns_response_envelope=record.manager_owns_response_envelope,
        event_loop_blocked=record.event_loop_blocked,
        outcome_category=record.outcome_category,
        sse_ping_count=ping_count,
        sse_heartbeat_interval_sec=record.sse_heartbeat_interval_sec,
        sse_final_response_events=final_response_count,
        stream_cancelled=record.stream_cancelled,
        child_task_cancelled=record.child_task_cancelled,
        child_process_cleaned_up=record.child_process_cleaned_up,
    )


class _TelemetryRequest:
    """Minimal FastAPI-compatible Request adapter for in-process telemetry runs."""

    def __init__(self, payload: dict[str, Any], headers: dict[str, str] | None = None):
        self._payload = payload
        self.headers = {k.lower(): v for k, v in (headers or {"accept": "text/event-stream"}).items()}

    async def json(self) -> dict[str, Any]:
        return self._payload


async def run_child_with_telemetry(
    payload: dict[str, Any],
    *,
    mcp_endpoint_fn: Callable[[Any], Awaitable[Any]],
    db_path: Path,
    headers: dict[str, str] | None = None,
    via_vpc_tunnel: bool = True,
    cancel_after_first_ping: bool = False,
) -> tuple[list[str], ChildProcessExecutionContext, dict[str, Any] | None]:
    """Execute a child /mcp request while collecting real telemetry into ChildProcessExecutionContext."""
    import asyncio

    req_headers = headers if headers is not None else {"accept": "text/event-stream"}
    arguments = payload.get("params", {}).get("arguments", {})
    raw_cmd = arguments.get("$", "") if isinstance(arguments, dict) else ""
    child_cmd = raw_cmd[6:] if isinstance(raw_cmd, str) and raw_cmd.startswith("child ") else str(raw_cmd)

    record = ChildTelemetryRecord(
        request_id=payload.get("id"),
        command=child_cmd,
        uses_vpc_tunnel_binding=via_vpc_tunnel,
        accept_header=req_headers.get("accept") or req_headers.get("Accept"),
        sqlite_tables_before=snapshot_sqlite_counts(db_path),
    )

    token = _ACTIVE_TELEMETRY.set(record)
    chunks: list[str] = []
    final_envelope: dict[str, Any] | None = None
    try:
        response = await mcp_endpoint_fn(_TelemetryRequest(payload, req_headers))
        iterator = response.body_iterator
        if cancel_after_first_ping:
            first_chunk = await anext(iterator)
            chunks.append(first_chunk)
            await asyncio.sleep(0.05)
            record.stream_cancelled = True
            await iterator.aclose()
        else:
            async for chunk in iterator:
                chunks.append(chunk)
            parsed = parse_sse_events(chunks)
            for event_name, data_text in parsed:
                if event_name == "response":
                    final_envelope = json.loads(data_text)
    finally:
        record.sqlite_tables_after = snapshot_sqlite_counts(db_path)
        _ACTIVE_TELEMETRY.reset(token)

    ctx = build_child_execution_context(record, sse_chunks=chunks)
    return chunks, ctx, final_envelope
