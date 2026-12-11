#!/usr/bin/env python3
"""Typed execution context, resolution result, and resolver schema for child execution."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ChildProcessExecutionContext:
    """Snapshot of observed inputs, process behavior, SSE events, and cleanup for one child call."""

    request_id: str | int | None
    command: str
    uses_vpc_tunnel_binding: bool = True
    uses_backend_mcp_endpoint: bool = True
    accept_header: str | None = "text/event-stream"
    sqlite_tables_created: dict[str, bool] = field(
        default_factory=lambda: {
            "jobs": False,
            "job_attempts": False,
            "job_events": False,
            "job_output": False,
        }
    )
    uses_detached_supervisor: bool = False
    spawns_separate_backend_process: bool = True
    process_group_isolated: bool = True
    drains_stdout_stderr_concurrently: bool = True
    stream_output_is_data_only: bool = True
    stdout_stderr_sent_as_sse_events: bool = False
    max_output_cap_bytes: int = 16384
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    utf8_replacement_used: bool = False
    output_warning_emitted: bool = True
    manager_owns_response_envelope: bool = True
    event_loop_blocked: bool = False
    outcome_category: str = "succeeded"
    sse_ping_count: int = 1
    sse_heartbeat_interval_sec: float | None = 10.0
    sse_final_response_events: int = 1
    stream_cancelled: bool = False
    child_task_cancelled: bool = False
    child_process_cleaned_up: bool = True


@dataclass(frozen=True)
class RequirementResolution:
    """Typed resolution returned by each requirement resolver function."""

    requirement_key: str
    satisfied: bool
    resolved_value: dict[str, Any]
    evidence: str


RequirementResolver = Callable[[ChildProcessExecutionContext], RequirementResolution]
ChildProcessRequirementsSchema = dict[str, RequirementResolver]


def resolve_shared_vpc_and_mcp_ingress(ctx: ChildProcessExecutionContext) -> RequirementResolution:
    return RequirementResolution(
        requirement_key="shared_vpc_and_mcp_ingress",
        satisfied=ctx.uses_vpc_tunnel_binding and ctx.uses_backend_mcp_endpoint,
        resolved_value={
            "via_vpc_tunnel<bool>": ctx.uses_vpc_tunnel_binding,
            "via_backend_mcp<bool>": ctx.uses_backend_mcp_endpoint,
        },
        evidence="Child calls enter via VPC_TUNNEL_SERVICE and backend POST /mcp.",
    )


def resolve_no_durable_job_id_or_sqlite_rows(ctx: ChildProcessExecutionContext) -> RequirementResolution:
    touched = [table for table, created in ctx.sqlite_tables_created.items() if created]
    return RequirementResolution(
        requirement_key="no_durable_job_id_or_sqlite_rows",
        satisfied=len(touched) == 0,
        resolved_value={
            "any_sqlite_table_written<bool>": len(touched) > 0,
            "tables_touched<list[str]>": touched,
        },
        evidence="Child execution creates no durable job ID or SQLite rows.",
    )


def resolve_no_detached_supervisor_used(ctx: ChildProcessExecutionContext) -> RequirementResolution:
    return RequirementResolution(
        requirement_key="no_detached_supervisor_used",
        satisfied=not ctx.uses_detached_supervisor,
        resolved_value={"uses_detached_supervisor<bool>": ctx.uses_detached_supervisor},
        evidence="Child execution does not use the detached background job supervisor.",
    )


def resolve_shared_validation_without_durable_rejection(
    ctx: ChildProcessExecutionContext,
) -> RequirementResolution:
    has_command = bool(ctx.command.strip())
    persisted = bool(ctx.sqlite_tables_created.get("jobs", False))
    return RequirementResolution(
        requirement_key="shared_validation_without_durable_rejection",
        satisfied=has_command and not persisted,
        resolved_value={
            "command_present<bool>": has_command,
            "persisted_as_rejected_job<bool>": persisted,
        },
        evidence="Uses shared runbash validation without creating a durable job record.",
    )


def resolve_separate_backend_host_process(ctx: ChildProcessExecutionContext) -> RequirementResolution:
    return RequirementResolution(
        requirement_key="separate_backend_host_process",
        satisfied=ctx.spawns_separate_backend_process,
        resolved_value={"separate_process<bool>": ctx.spawns_separate_backend_process},
        evidence="Bash executes in a separate process on the backend host.",
    )


def resolve_process_group_isolation_and_cleanup(
    ctx: ChildProcessExecutionContext,
) -> RequirementResolution:
    return RequirementResolution(
        requirement_key="process_group_isolation_and_cleanup",
        satisfied=ctx.process_group_isolated and ctx.child_process_cleaned_up,
        resolved_value={
            "process_group_isolated<bool>": ctx.process_group_isolated,
            "child_process_cleaned_up<bool>": ctx.child_process_cleaned_up,
        },
        evidence="Isolates process group where supported and cleans up child processes.",
    )


def resolve_concurrent_stdout_stderr_draining(
    ctx: ChildProcessExecutionContext,
) -> RequirementResolution:
    return RequirementResolution(
        requirement_key="concurrent_stdout_stderr_draining",
        satisfied=ctx.drains_stdout_stderr_concurrently,
        resolved_value={"concurrent_drain<bool>": ctx.drains_stdout_stderr_concurrently},
        evidence="Drains stdout and stderr concurrently to avoid full-pipe deadlocks.",
    )


def resolve_streams_treated_as_data_not_mcp_or_sse(
    ctx: ChildProcessExecutionContext,
) -> RequirementResolution:
    satisfied = ctx.stream_output_is_data_only and not ctx.stdout_stderr_sent_as_sse_events
    return RequirementResolution(
        requirement_key="streams_treated_as_data_not_mcp_or_sse",
        satisfied=satisfied,
        resolved_value={
            "data_only<bool>": ctx.stream_output_is_data_only,
            "leaked_to_sse<bool>": ctx.stdout_stderr_sent_as_sse_events,
        },
        evidence="Captured stdout/stderr is returned as data in the final result, not SSE events.",
    )


def resolve_bounded_output_and_utf8_replacement(
    ctx: ChildProcessExecutionContext,
) -> RequirementResolution:
    replacement_safe = (not ctx.utf8_replacement_used) or ctx.output_warning_emitted
    satisfied = ctx.max_output_cap_bytes > 0 and replacement_safe
    return RequirementResolution(
        requirement_key="bounded_output_and_utf8_replacement",
        satisfied=satisfied,
        resolved_value={
            "cap_bytes<int>": ctx.max_output_cap_bytes,
            "stdout_truncated<bool>": ctx.stdout_truncated,
            "stderr_truncated<bool>": ctx.stderr_truncated,
            "replacement_safe<bool>": replacement_safe,
        },
        evidence="Enforces RUNBASH_MAX_OUTPUT_CHARS byte cap, flags truncation, and warns on replacement.",
    )


def resolve_manager_owns_all_responses_and_errors(
    ctx: ChildProcessExecutionContext,
) -> RequirementResolution:
    satisfied = ctx.manager_owns_response_envelope and bool(ctx.outcome_category.strip())
    return RequirementResolution(
        requirement_key="manager_owns_all_responses_and_errors",
        satisfied=satisfied,
        resolved_value={
            "manager_owned<bool>": ctx.manager_owns_response_envelope,
            "outcome_category<str>": ctx.outcome_category,
        },
        evidence="Backend manager owns all child MCP response and error envelopes.",
    )


def resolve_non_blocking_event_loop_execution(
    ctx: ChildProcessExecutionContext,
) -> RequirementResolution:
    return RequirementResolution(
        requirement_key="non_blocking_event_loop_execution",
        satisfied=not ctx.event_loop_blocked,
        resolved_value={"non_blocking<bool>": not ctx.event_loop_blocked},
        evidence="Child execution awaits process completion without blocking the event loop.",
    )


def resolve_worker_requests_sse_for_child_only(
    ctx: ChildProcessExecutionContext,
) -> RequirementResolution:
    sse_requested = ctx.accept_header == "text/event-stream"
    return RequirementResolution(
        requirement_key="worker_requests_sse_for_child_only",
        satisfied=sse_requested,
        resolved_value={
            "accept_header<str|None>": ctx.accept_header,
            "sse_requested<bool>": sse_requested,
        },
        evidence="Worker requests Accept: text/event-stream for child calls.",
    )


def resolve_sse_pings_then_single_final_response(
    ctx: ChildProcessExecutionContext,
) -> RequirementResolution:
    satisfied = ctx.sse_ping_count >= 1 and ctx.sse_final_response_events == 1
    return RequirementResolution(
        requirement_key="sse_pings_then_single_final_response",
        satisfied=satisfied,
        resolved_value={
            "ping_count<int>": ctx.sse_ping_count,
            "heartbeat_interval_sec<float|None>": ctx.sse_heartbeat_interval_sec,
            "final_response_count<int>": ctx.sse_final_response_events,
            "preserved_request_id<str|int|None>": ctx.request_id,
        },
        evidence="Emits pings and one final response event preserving original request ID.",
    )


def resolve_stream_cancellation_terminates_child_workload(
    ctx: ChildProcessExecutionContext,
) -> RequirementResolution:
    satisfied = (not ctx.stream_cancelled) or (
        ctx.child_task_cancelled and ctx.child_process_cleaned_up
    )
    return RequirementResolution(
        requirement_key="stream_cancellation_terminates_child_workload",
        satisfied=satisfied,
        resolved_value={
            "stream_cancelled<bool>": ctx.stream_cancelled,
            "task_cancelled<bool>": ctx.child_task_cancelled,
            "workload_cleaned_up<bool>": ctx.child_process_cleaned_up,
        },
        evidence="Stream cancellation cancels the child task and cleans up the child process.",
    )


CHILD_PROCESS_REQUIREMENTS_SCHEMA: ChildProcessRequirementsSchema = {
    "shared_vpc_and_mcp_ingress": resolve_shared_vpc_and_mcp_ingress,
    "no_durable_job_id_or_sqlite_rows": resolve_no_durable_job_id_or_sqlite_rows,
    "no_detached_supervisor_used": resolve_no_detached_supervisor_used,
    "shared_validation_without_durable_rejection": resolve_shared_validation_without_durable_rejection,
    "separate_backend_host_process": resolve_separate_backend_host_process,
    "process_group_isolation_and_cleanup": resolve_process_group_isolation_and_cleanup,
    "concurrent_stdout_stderr_draining": resolve_concurrent_stdout_stderr_draining,
    "streams_treated_as_data_not_mcp_or_sse": resolve_streams_treated_as_data_not_mcp_or_sse,
    "bounded_output_and_utf8_replacement": resolve_bounded_output_and_utf8_replacement,
    "manager_owns_all_responses_and_errors": resolve_manager_owns_all_responses_and_errors,
    "non_blocking_event_loop_execution": resolve_non_blocking_event_loop_execution,
    "worker_requests_sse_for_child_only": resolve_worker_requests_sse_for_child_only,
    "sse_pings_then_single_final_response": resolve_sse_pings_then_single_final_response,
    "stream_cancellation_terminates_child_workload": resolve_stream_cancellation_terminates_child_workload,
}
