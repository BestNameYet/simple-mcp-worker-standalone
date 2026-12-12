#!/usr/bin/env python3
"""Typed ingress context, resolution result, and resolver schema for Worker ingress."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class WorkerIngressContext:
    """Snapshot of observed Cloudflare Worker runbash ingress, routing, and output behavior."""

    command: str
    non_empty_command_validated: bool = True
    uses_vpc_tunnel_binding: bool = True
    backend_endpoint: str = "http://vpc-tunnel.internal/mcp"
    accept_header: str = "application/json"
    is_child_command: bool = False
    spawns_local_os_process: bool = False
    maintains_independent_job_status: bool = False
    preserves_text: bool = True
    preserves_is_error: bool = True
    preserves_structured_content: bool = True
    sse_heartbeats_ignored_as_tool_content: bool = True
    normalizes_failures_to_tool_error: bool = True


@dataclass(frozen=True)
class RequirementResolution:
    """Typed resolution returned by each requirement resolver function."""

    requirement_key: str
    satisfied: bool
    resolved_value: dict[str, Any]
    evidence: str


RequirementResolver = Callable[[WorkerIngressContext], RequirementResolution]
WorkerIngressRequirementsSchema = dict[str, RequirementResolver]


def resolve_non_empty_command_validation(ctx: WorkerIngressContext) -> RequirementResolution:
    return RequirementResolution(
        requirement_key="non_empty_command_validation",
        satisfied=(ctx.non_empty_command_validated and bool(ctx.command.strip())),
        resolved_value={
            "command_validated<bool>": ctx.non_empty_command_validated,
            "command<str>": ctx.command,
        },
        evidence="Worker validates a non-empty command string ($) before forwarding.",
    )


def resolve_single_vpc_tunnel_mcp_endpoint(ctx: WorkerIngressContext) -> RequirementResolution:
    return RequirementResolution(
        requirement_key="single_vpc_tunnel_mcp_endpoint",
        satisfied=(ctx.uses_vpc_tunnel_binding and ctx.backend_endpoint == "http://vpc-tunnel.internal/mcp"),
        resolved_value={
            "uses_vpc_tunnel_binding<bool>": ctx.uses_vpc_tunnel_binding,
            "backend_endpoint<str>": ctx.backend_endpoint,
        },
        evidence="Worker forwards every runbash call through VPC_TUNNEL_SERVICE to POST /mcp.",
    )


def resolve_sse_accept_header_for_child_only(ctx: WorkerIngressContext) -> RequirementResolution:
    child_ok = (not ctx.is_child_command) or (ctx.accept_header == "text/event-stream")
    non_child_ok = ctx.is_child_command or (ctx.accept_header == "application/json")
    return RequirementResolution(
        requirement_key="sse_accept_header_for_child_only",
        satisfied=(child_ok and non_child_ok),
        resolved_value={
            "is_child_command<bool>": ctx.is_child_command,
            "accept_header<str>": ctx.accept_header,
        },
        evidence="Worker requests text/event-stream only for child calls and application/json otherwise.",
    )


def resolve_no_local_worker_os_process(ctx: WorkerIngressContext) -> RequirementResolution:
    return RequirementResolution(
        requirement_key="no_local_worker_os_process",
        satisfied=(not ctx.spawns_local_os_process),
        resolved_value={"spawns_local_os_process<bool>": ctx.spawns_local_os_process},
        evidence="Worker never spawns local or OS processes.",
    )


def resolve_no_independent_worker_job_status(ctx: WorkerIngressContext) -> RequirementResolution:
    return RequirementResolution(
        requirement_key="no_independent_worker_job_status",
        satisfied=(not ctx.maintains_independent_job_status),
        resolved_value={"maintains_independent_job_status<bool>": ctx.maintains_independent_job_status},
        evidence="Worker acts purely as transport/presentation and does not maintain independent job status.",
    )


def resolve_preserves_backend_mcp_result_fields(ctx: WorkerIngressContext) -> RequirementResolution:
    return RequirementResolution(
        requirement_key="preserves_backend_mcp_result_fields",
        satisfied=(ctx.preserves_text and ctx.preserves_is_error and ctx.preserves_structured_content),
        resolved_value={
            "preserves_text<bool>": ctx.preserves_text,
            "preserves_is_error<bool>": ctx.preserves_is_error,
            "preserves_structured_content<bool>": ctx.preserves_structured_content,
        },
        evidence="Worker preserves text, isError, and structuredContent from the backend response.",
    )


def resolve_ignores_sse_heartbeats_as_tool_content(ctx: WorkerIngressContext) -> RequirementResolution:
    return RequirementResolution(
        requirement_key="ignores_sse_heartbeats_as_tool_content",
        satisfied=((not ctx.is_child_command) or ctx.sse_heartbeats_ignored_as_tool_content),
        resolved_value={
            "is_child_command<bool>": ctx.is_child_command,
            "sse_heartbeats_ignored<bool>": ctx.sse_heartbeats_ignored_as_tool_content,
        },
        evidence="Worker consumes SSE heartbeat events and ignores them as tool content.",
    )


def resolve_normalizes_transport_and_rpc_failures(ctx: WorkerIngressContext) -> RequirementResolution:
    return RequirementResolution(
        requirement_key="normalizes_transport_and_rpc_failures",
        satisfied=ctx.normalizes_failures_to_tool_error,
        resolved_value={"normalizes_failures<bool>": ctx.normalizes_failures_to_tool_error},
        evidence="Worker converts missing binding, transport, HTTP, RPC, and response errors into structured tool errors.",
    )


WORKER_INGRESS_CONTRACT_REQUIREMENTS_SCHEMA: WorkerIngressRequirementsSchema = {
    "non_empty_command_validation": resolve_non_empty_command_validation,
    "single_vpc_tunnel_mcp_endpoint": resolve_single_vpc_tunnel_mcp_endpoint,
    "sse_accept_header_for_child_only": resolve_sse_accept_header_for_child_only,
    "no_local_worker_os_process": resolve_no_local_worker_os_process,
    "no_independent_worker_job_status": resolve_no_independent_worker_job_status,
    "preserves_backend_mcp_result_fields": resolve_preserves_backend_mcp_result_fields,
    "ignores_sse_heartbeats_as_tool_content": resolve_ignores_sse_heartbeats_as_tool_content,
    "normalizes_transport_and_rpc_failures": resolve_normalizes_transport_and_rpc_failures,
}
