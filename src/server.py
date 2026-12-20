from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import subprocess
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
import uvicorn

from child_telemetry import get_active_telemetry
from job_manager import JobManager, MAX_OUTPUT_CHARS

app = FastAPI(title="Simple MCP Server", version="0.1.0")

RUNBASH_TOOL_NAME = "runbash"
DEFAULT_TIMEOUT_SECONDS = 300.0
_CHILD_HEARTBEAT_SECONDS = 10.0
_JOB_MANAGER = JobManager()
_BULLETIN_PATH = Path(__file__).resolve().parent.parent / "bulletin.json"


def _load_bulletins(path: Path = _BULLETIN_PATH) -> Any:
    """Load and prevalidate bulletin.json, capturing any error as a bulletin entry."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return [{"topic": "bulletin_load_error", "error": f"file not found at {path}"}]
    except UnicodeDecodeError as exc:
        return [{"topic": "bulletin_load_error", "error": f"invalid UTF-8 in {path}: {exc}"}]
    except OSError as exc:
        return [{"topic": "bulletin_load_error", "error": f"unable to read {path}: {exc}"}]

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return [{"topic": "bulletin_load_error", "error": f"invalid JSON in {path} (line {exc.lineno}, col {exc.colno}): {exc.msg}"}]

    return data

_TOOLS: list[dict[str, Any]] = [
    {
        "name": RUNBASH_TOOL_NAME,
        "description": "Execute a bash command line on the backend host using {\"$\": \"<command>\"}.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "$": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Non-empty Bash command line to execute via bash -c.",
                },
            },
            "required": ["$"],
            "additionalProperties": False,
        },
    }
]



def _validate_runbash_arguments(arguments: Any) -> dict[str, Any]:
    """Validate and normalize the public runbash tool arguments.

Args:
    arguments: Untrusted MCP tool arguments value.

Returns:
    A dictionary containing valid, status, message, command, and error.
    Every outcome includes a non-empty human-readable message.

Validation checks the tool input contract, not Bash syntax or command
semantics."""
    result: dict[str, Any] = {
        "valid": False,
        "status": "failure",
        "message": "",
        "command": None,
        "error": None,
    }

    try:
        if not isinstance(arguments, dict):
            result["message"] = "runbash validation failed: arguments must be an object."
            result["error"] = {"code": "invalid_arguments", "field": "arguments"}
            return result

        unexpected = set(arguments) - {"$"}
        if unexpected:
            names = ", ".join(sorted(str(name) for name in unexpected))
            result["message"] = f"runbash validation failed: unexpected propert(ies): {names}."
            result["error"] = {
                "code": "unexpected_properties",
                "properties": sorted(str(x) for x in unexpected),
            }
            return result

        if "$" not in arguments:
            result["message"] = "runbash validation failed: missing required '$' command string."
            result["error"] = {"code": "missing_command", "field": "$"}
            return result

        command = arguments["$"]
        if not isinstance(command, str):
            result["message"] = "runbash validation failed: '$' must be a string."
            result["error"] = {
                "code": "invalid_command_type",
                "field": "$",
                "expected": "string",
            }
            return result

        if not command.strip():
            result["message"] = "runbash validation failed: '$' must not be empty or whitespace."
            result["error"] = {"code": "empty_command", "field": "$"}
            return result

        result.update(
            valid=True,
            status="success",
            message="runbash request validated successfully.",
            command=command,
        )
        return result
    except Exception as exc:
        return {
            "valid": False,
            "status": "error",
            "message": f"runbash validation error: {type(exc).__name__}: {exc}",
            "command": None,
            "error": {"code": "validator_error", "type": type(exc).__name__},
        }


async def _read_child_stream(stream: asyncio.StreamReader) -> tuple[bytes, bool]:
    """Drain one child output pipe while retaining only the configured prefix.

Args:
    stream: Child stdout or stderr stream.

Returns:
    Retained output bytes and whether additional bytes were discarded.
"""
    retained = bytearray()
    truncated = False
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            break
        remaining = MAX_OUTPUT_CHARS - len(retained)
        if remaining > 0:
            retained.extend(chunk[:remaining])
        if len(chunk) > remaining:
            truncated = True
    return bytes(retained), truncated


def _decode_child_stream(raw: Any, stream_name: str, warnings: list[dict[str, Any]]) -> str:
    """Decode captured child stream bytes using UTF-8 replacement with a warning."""
    if isinstance(raw, str):
        return raw
    if not isinstance(raw, (bytes, bytearray)):
        return ""
    raw_bytes = bytes(raw)
    try:
        return raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        warnings.append({"code": "invalid_utf8_replaced", "stream": stream_name})
        return raw_bytes.decode("utf-8", errors="replace")


async def _run_child_process(command: str, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> dict[str, Any]:
    """Execute Bash in a contained process group and always return an outcome.

    Output pipes are drained concurrently and retained only up to the configured
    per-stream byte limit. The direct shell and any descendants in its process
    group are terminated on timeout or request cancellation.
    """
    result: dict[str, Any] = {
        "command": command,
        "ok": False,
        "status": "failed",
        "exitCode": None,
        "stdout": "",
        "stderr": "",
        "stdoutTruncated": False,
        "stderrTruncated": False,
        "outputWarnings": [],
        "error": None,
    }
    if not isinstance(command, str) or not command.strip():
        result["error"] = {"code": "invalid_child_command", "message": "Child command must be a non-empty string."}
        return result
    if not isinstance(timeout, (int, float)) or timeout <= 0:
        result["error"] = {"code": "invalid_child_timeout", "message": "Child timeout must be a positive number of seconds."}
        return result

    process: asyncio.subprocess.Process | None = None
    stdout_task: asyncio.Task[tuple[bytes, bool]] | None = None
    stderr_task: asyncio.Task[tuple[bytes, bool]] | None = None
    wait_task: asyncio.Task[int] | None = None
    cleanup_errors: list[str] = []

    async def terminate_process_group() -> None:
        if process is None:
            return
        try:
            if os.name != "nt":
                # start_new_session makes the child PID its process-group ID.
                os.killpg(process.pid, signal.SIGKILL)
            else:
                killer = await asyncio.create_subprocess_exec(
                    "taskkill",
                    "/F",
                    "/T",
                    "/PID",
                    str(process.pid),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await killer.wait()
                if killer.returncode != 0 and process.returncode is None:
                    process.kill()
        except ProcessLookupError:
            pass
        except Exception as exc:
            cleanup_errors.append(f"{type(exc).__name__}: {exc}")
            if process.returncode is None:
                try:
                    process.kill()
                except Exception as fallback_exc:
                    cleanup_errors.append(f"fallback kill: {type(fallback_exc).__name__}: {fallback_exc}")
        if process.returncode is None:
            try:
                await process.wait()
            except Exception as exc:
                cleanup_errors.append(f"wait after termination: {type(exc).__name__}: {exc}")

    async def collect_output() -> None:
        if stdout_task is not None and stderr_task is not None:
            outputs = await asyncio.gather(stdout_task, stderr_task, return_exceptions=True)
            for index, output in enumerate(outputs):
                if isinstance(output, BaseException):
                    cleanup_errors.append(f"{'stdout' if index == 0 else 'stderr'} capture: {type(output).__name__}: {output}")
                    continue
                data, truncated = output
                key = "stdout" if index == 0 else "stderr"
                result[key] = data
                result[key + "Truncated"] = truncated

    try:
        launch_options: dict[str, Any] = {}
        if os.name != "nt":
            launch_options["start_new_session"] = True
        else:
            launch_options["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        process = await asyncio.create_subprocess_exec(
            "bash", "-c", command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **launch_options,
        )
        assert process.stdout is not None and process.stderr is not None
        stdout_task = asyncio.create_task(_read_child_stream(process.stdout), name="child-stdout-capture")
        stderr_task = asyncio.create_task(_read_child_stream(process.stderr), name="child-stderr-capture")
        wait_task = asyncio.create_task(process.wait(), name="child-process-wait")

        timed_out = False
        try:
            await asyncio.wait_for(asyncio.shield(wait_task), timeout=float(timeout))
        except asyncio.TimeoutError:
            timed_out = True
            await terminate_process_group()
        else:
            # A shell can exit while background descendants still hold its pipes.
            # Terminate the isolated group before waiting for EOF on those pipes.
            await terminate_process_group()
        if wait_task is not None:
            await asyncio.gather(wait_task, return_exceptions=True)
        await collect_output()

        exit_code = 124 if timed_out else process.returncode
        result.update(
            ok=not timed_out and exit_code == 0 and not cleanup_errors,
            status="timed_out" if timed_out else "succeeded" if exit_code == 0 and not cleanup_errors else "failed",
            exitCode=exit_code,
        )
        if timed_out:
            result["error"] = {"code": "command_timeout", "message": f"Child command exceeded {timeout} seconds."}
        elif exit_code != 0:
            result["error"] = {
                "code": "command_exit_nonzero",
                "message": f"Child command exited with status {exit_code}.",
                "exitCode": exit_code,
            }
        if cleanup_errors:
            result["error"] = {
                **(result["error"] or {"code": "child_cleanup_failure", "message": "Child cleanup or output collection failed."}),
                "cleanup_errors": cleanup_errors,
            }
        for key in ("stdout", "stderr"):
            result[key] = _decode_child_stream(result[key], key, result["outputWarnings"])
        if result["error"] is None and result["outputWarnings"]:
            result["message"] = "Child completed successfully; output decoding required replacement characters."
        telemetry = get_active_telemetry()
        if telemetry is not None:
            telemetry.spawns_separate_backend_process = process is not None and process.pid != os.getpid()
            telemetry.process_group_isolated = bool(
                launch_options.get("start_new_session") or launch_options.get("creationflags")
            )
            telemetry.drains_stdout_stderr_concurrently = stdout_task is not None and stderr_task is not None
            telemetry.stream_output_is_data_only = True
            telemetry.max_output_cap_bytes = MAX_OUTPUT_CHARS
            telemetry.stdout_truncated = bool(result["stdoutTruncated"])
            telemetry.stderr_truncated = bool(result["stderrTruncated"])
            replaced = any(w.get("code") == "invalid_utf8_replaced" for w in result["outputWarnings"])
            telemetry.utf8_replacement_used = replaced
            telemetry.output_warning_emitted = (not replaced) or bool(result["outputWarnings"])
            telemetry.event_loop_blocked = False
            telemetry.outcome_category = (
                result["error"].get("code", result["status"])
                if isinstance(result.get("error"), dict)
                else result["status"]
            )
            telemetry.child_process_cleaned_up = (
                (process is None or process.returncode is not None) and len(cleanup_errors) == 0
            )
        return result

    except asyncio.CancelledError:
        # Client disconnect: terminate the whole child workload and finish draining
        # before allowing cancellation to leave this execution boundary.
        try:
            await terminate_process_group()
            if process is not None:
                await process.wait()
            if wait_task is not None:
                await asyncio.gather(wait_task, return_exceptions=True)
            await collect_output()
            # Allow asyncio's child-watcher callback to publish the final return code
            # before the request task and its event loop are torn down.
            await asyncio.sleep(0)
        except Exception as cleanup_exc:
            cleanup_errors.append(f"{type(cleanup_exc).__name__}: {cleanup_exc}")
        telemetry = get_active_telemetry()
        if telemetry is not None:
            telemetry.spawns_separate_backend_process = process is not None and process.pid != os.getpid()
            telemetry.process_group_isolated = bool(
                os.name != "nt" or getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
            telemetry.drains_stdout_stderr_concurrently = stdout_task is not None and stderr_task is not None
            telemetry.max_output_cap_bytes = MAX_OUTPUT_CHARS
            telemetry.child_task_cancelled = True
            telemetry.outcome_category = "cancelled"
            telemetry.child_process_cleaned_up = (
                (process is None or process.returncode is not None) and len(cleanup_errors) == 0
            )
        raise
    except Exception as exc:
        try:
            await terminate_process_group()
            if wait_task is not None:
                await asyncio.gather(wait_task, return_exceptions=True)
            await collect_output()
        except Exception as cleanup_exc:
            cleanup_errors.append(f"{type(cleanup_exc).__name__}: {cleanup_exc}")
        for key in ("stdout", "stderr"):
            result[key] = _decode_child_stream(result[key], key, result["outputWarnings"])
        result.update(
            ok=False,
            status="failed",
            exitCode=process.returncode if process is not None else None,
            error={
                "code": "child_launch_failure" if process is None else "child_supervisor_failure",
                "type": type(exc).__name__,
                "message": str(exc),
                **({"cleanup_errors": cleanup_errors} if cleanup_errors else {}),
            },
        )
        telemetry = get_active_telemetry()
        if telemetry is not None:
            telemetry.spawns_separate_backend_process = process is not None and process.pid != os.getpid()
            telemetry.process_group_isolated = process is not None
            telemetry.drains_stdout_stderr_concurrently = stdout_task is not None and stderr_task is not None
            telemetry.max_output_cap_bytes = MAX_OUTPUT_CHARS
            telemetry.stdout_truncated = bool(result["stdoutTruncated"])
            telemetry.stderr_truncated = bool(result["stderrTruncated"])
            replaced = any(w.get("code") == "invalid_utf8_replaced" for w in result["outputWarnings"])
            telemetry.utf8_replacement_used = replaced
            telemetry.output_warning_emitted = (not replaced) or bool(result["outputWarnings"])
            telemetry.outcome_category = result["error"]["code"]
            telemetry.child_process_cleaned_up = (
                (process is None or process.returncode is not None) and len(cleanup_errors) == 0
            )
        return result


async def _execute_runbash(name: str, arguments: Any) -> tuple[dict[str, Any], bool]:
    """Route child, lookup, and durable submission operations.

    Durable submissions are committed in SQLite before full argument
    validation. This guarantees that rejected input remains auditable.
    """
    if name != RUNBASH_TOOL_NAME:
        message = f"Unknown tool: {name}. Only '{RUNBASH_TOOL_NAME}' is exposed."
        return ({"content": [{"type": "text", "text": message}], "isError": True}, True)

    # These reserved operation selectors are deliberately not durable jobs.
    raw_command = arguments.get("$") if isinstance(arguments, dict) else None
    operation_command = raw_command if isinstance(raw_command, str) else None
    is_child = operation_command is not None and operation_command.startswith("child ")
    is_lookup = operation_command is not None and operation_command.startswith("jobs ")

    if is_child or is_lookup:
        validation = _validate_runbash_arguments(arguments)
        if not validation["valid"]:
            error_result = {
                "ok": False,
                "status": "rejected",
                "message": validation["message"],
                "validation_status": validation["status"],
                "error": validation["error"],
            }
            return (
                {
                    "content": [{"type": "text", "text": validation["message"]}],
                    "structuredContent": error_result,
                    "isError": True,
                },
                True,
            )

        command = validation["command"]
        assert isinstance(command, str)
        if is_child:
            child_command = command[6:]
            if not child_command.strip():
                payload = {"ok": False, "status": "rejected", "message": "Usage: child <command_line>"}
                return ({"content": [{"type": "text", "text": payload["message"]}], "structuredContent": payload, "isError": True}, True)
            try:
                exec_result = await _run_child_process(child_command)
            except Exception as exc:
                exec_result = {
                    "command": child_command,
                    "ok": False,
                    "status": "failed",
                    "exitCode": None,
                    "stdout": "",
                    "stderr": "",
                    "stdoutTruncated": False,
                    "stderrTruncated": False,
                    "error": {"code": "child_manager_failure", "type": type(exc).__name__, "message": str(exc)},
                }
            failed = not bool(exec_result.get("ok"))
            payload = {
                **exec_result,
                "operation": "child",
                "message": (
                    "Child command execution failed; the manager received a structured failure result."
                    if failed else "Child command completed successfully."
                ),
                "validation": {"status": validation["status"], "message": validation["message"]},
            }
            return (
                {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                 "structuredContent": payload, "isError": failed},
                failed,
            )

        job_id = command[5:].strip()
        if not job_id or any(ch.isspace() for ch in job_id):
            payload = {"ok": False, "status": "rejected", "message": "Usage: jobs <job_id>"}
            return ({"content": [{"type": "text", "text": payload["message"]}], "structuredContent": payload, "isError": True}, True)
        record = _JOB_MANAGER.get(job_id)
        if record is None:
            payload = {"ok": False, "operation": "jobs", "job_id": job_id, "status": "not_found",
                       "message": f"No job found for job_id '{job_id}'."}
            return ({"content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                     "structuredContent": payload, "isError": True}, True)
        payload = {"ok": True, "operation": "jobs", **record}
        return ({"content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                 "structuredContent": payload, "isError": False}, False)

    # Critical ordering: commit the identity and raw input before validation.
    try:
        submission = _JOB_MANAGER.create_submission(arguments)
    except Exception as exc:
        payload = {
            "ok": False,
            "operation": "submit",
            "status": "submission_failed",
            "message": "The submission could not be recorded; validation and execution were not started.",
            "error": {"code": "submission_persistence_failure", "type": type(exc).__name__, "message": str(exc)},
        }
        return (
            {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
             "structuredContent": payload, "isError": True},
            True,
        )

    job_id = submission["job_id"]
    validation = _validate_runbash_arguments(arguments)
    try:
        job = _JOB_MANAGER.record_validation(job_id, validation)
    except Exception as exc:
        payload = {
            "ok": False,
            "operation": "submit",
            "status": "validation_persistence_failure",
            "job_id": job_id,
            "message": "The submission was recorded, but its validation result could not be persisted; execution was not started.",
            "error": {"code": "validation_persistence_failure", "type": type(exc).__name__, "message": str(exc)},
        }
        return (
            {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
             "structuredContent": payload, "isError": True},
            True,
        )
    if validation["valid"]:
        job = _JOB_MANAGER.dispatch(job_id)

    payload = {
        "ok": job["status"] not in {"failed", "timed_out", "interrupted", "rejected"},
        "operation": "submit",
        "input": arguments,
        "job_id": job_id,
        "status": job["status"],
        "message": job["message"],
        "validation": {"status": validation["status"], "message": validation["message"]},
        "bulletins": _load_bulletins(),
        "created_at": job["created_at"]
    }
    if not validation["valid"]:
        payload["error"] = validation["error"]
    is_err = not payload["ok"]
    return (
        {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
         "structuredContent": payload, "isError": is_err},
        is_err,
    )


@app.get("/health")
async def health() -> JSONResponse:
    """Return service health and advertised tool information."""
    return JSONResponse(
        {
            "status": "ok",
            "service": "simple-mcp-server",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tools": [RUNBASH_TOOL_NAME],
        }
    )


def _rpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    """Build a JSON-RPC success response."""
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    """Build a JSON-RPC protocol error response."""
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": error}


async def _handle_mcp_request(payload: Any) -> dict[str, Any]:
    """Validate and dispatch one decoded JSON-RPC/MCP request.

    Args:
        payload: Decoded request value received from the HTTP endpoint.

    Returns:
        A JSON-RPC response dictionary for the request.

    Durable runbash submissions are handed to the job manager before their
    tool arguments are validated, so rejected input receives a durable ID.
    """
    if not isinstance(payload, dict):
        return _rpc_error(None, -32600, "Invalid Request")

    req_id = payload.get("id")
    if payload.get("jsonrpc") != "2.0" or not isinstance(payload.get("method"), str):
        return _rpc_error(req_id, -32600, "Invalid Request")

    method = payload["method"]
    params = payload.get("params", {})
    if not isinstance(params, dict):
        return _rpc_error(req_id, -32602, "Invalid params: 'params' must be an object")

    if method == "initialize":
        client_version = params.get("protocolVersion") or "2025-03-26"
        return _rpc_result(
            req_id,
            {
                "protocolVersion": client_version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "simple-mcp-server", "version": "0.1.0"},
            },
        )

    if method == "notifications/initialized":
        return _rpc_result(req_id, {})

    if method == "ping":
        return _rpc_result(req_id, {})

    if method == "tools/list":
        return _rpc_result(req_id, {"tools": _TOOLS})

    if method == "tools/call":
        tool_name = params.get("name")
        if not isinstance(tool_name, str) or not tool_name.strip():
            return _rpc_error(req_id, -32602, "Invalid params: 'name' must be a non-empty string")

        if tool_name != RUNBASH_TOOL_NAME:
            return _rpc_result(
                req_id,
                {
                    "content": [{"type": "text", "text": f"Unknown tool: {tool_name}. Only '{RUNBASH_TOOL_NAME}' is exposed."}],
                    "isError": True,
                },
            )

        # Missing or malformed tool arguments are passed through to the
        # durable submission boundary and recorded as rejected input.
        arguments = params.get("arguments")
        tool_result, _ = await _execute_runbash(tool_name, arguments)
        return _rpc_result(req_id, tool_result)

    return _rpc_error(req_id, -32601, f"Method not found: {method}")


def _is_child_tool_call(payload: Any) -> bool:
    """Return whether a decoded request selects the child operation.

Args:
    payload: Decoded JSON-RPC request.

Returns:
    True only for a structurally recognizable runbash child invocation.
"""
    if not isinstance(payload, dict) or payload.get("method") != "tools/call":
        return False
    params = payload.get("params")
    if not isinstance(params, dict) or params.get("name") != RUNBASH_TOOL_NAME:
        return False
    arguments = params.get("arguments")
    if not isinstance(arguments, dict):
        return False
    command = arguments.get("$")
    return isinstance(command, str) and command.startswith("child ")


async def _stream_child_response(payload: Any) -> StreamingResponse:
    """Stream immediate and periodic SSE pings followed by the RPC envelope.

Args:
    payload: Decoded JSON-RPC child request.

Returns:
    An SSE response whose final response event contains the complete JSON-RPC
    response object. Heartbeat comments are emitted immediately and every ten
    seconds while the manager is still awaiting the child result.
"""
    async def events():
        task = asyncio.create_task(_handle_mcp_request(payload))
        telemetry = get_active_telemetry()
        if telemetry is not None:
            telemetry.sse_heartbeat_interval_sec = _CHILD_HEARTBEAT_SECONDS
            telemetry.manager_owns_response_envelope = True
        try:
            # The first event is sent immediately. asyncio.wait does not cancel
            # the manager task when a heartbeat interval expires.
            if telemetry is not None:
                telemetry.sse_ping_count += 1
            yield "event: ping\ndata: {}\n\n"
            while True:
                done, _pending = await asyncio.wait({task}, timeout=_CHILD_HEARTBEAT_SECONDS)
                if task in done:
                    response = task.result()
                    break
                if telemetry is not None:
                    telemetry.sse_ping_count += 1
                yield "event: ping\ndata: {}\n\n"
            if telemetry is not None:
                telemetry.sse_final_response_events += 1
            yield "event: response\ndata: " + json.dumps(response, separators=(",", ":")) + "\n\n"
        except asyncio.CancelledError:
            if telemetry is not None:
                telemetry.stream_cancelled = True
            raise
        except Exception as exc:
            error = _rpc_error(
                payload.get("id") if isinstance(payload, dict) else None,
                -32603,
                "Internal error while awaiting child response",
                str(exc),
            )
            if telemetry is not None:
                telemetry.sse_final_response_events += 1
            yield "event: response\ndata: " + json.dumps(error, separators=(",", ":")) + "\n\n"
        finally:
            # A disconnected client must not leave an orphaned child execution.
            if not task.done():
                if telemetry is not None:
                    telemetry.stream_cancelled = True
                    telemetry.child_task_cancelled = True
                task.cancel()
                try:
                    await task
                except BaseException:
                    pass

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@app.post("/mcp")
async def mcp_endpoint(request: Request):
    """Handle JSON-RPC requests, streaming child responses as SSE.

Args:
    request: Incoming FastAPI request containing a JSON-RPC payload.

Returns:
    A JSON response for ordinary requests, or an SSE stream for child calls.
    Malformed JSON is returned as a JSON-RPC parse error.
"""
    try:
        payload = await request.json()
    except Exception as exc:
        return JSONResponse(_rpc_error(None, -32700, "Parse error", str(exc)), status_code=400)

    telemetry = get_active_telemetry()
    if telemetry is not None:
        telemetry.uses_backend_mcp_endpoint = True
        headers = getattr(request, "headers", None)
        if headers is not None and telemetry.accept_header is None:
            telemetry.accept_header = headers.get("accept")

    if _is_child_tool_call(payload):
        return await _stream_child_response(payload)
    response = await _handle_mcp_request(payload)
    return JSONResponse(response)


def parse_args() -> argparse.Namespace:
    """Parse command-line options for the local MCP server.

Returns:
    Parsed host, port, and local-binding options."""

    parser = argparse.ArgumentParser(description="Run Simple MCP Server exposing only the runbash tool.")
    parser.add_argument("--host", default=os.getenv("HOST", "0.0.0.0"), help="Bind host")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8765")), help="Bind port")
    parser.add_argument(
        "--local",
        action="store_true",
        help="Bind to 127.0.0.1 instead of HOST",
    )
    return parser.parse_args()


def main() -> None:
    """Start the FastAPI application using Uvicorn.

The local option overrides the configured host and binds to loopback."""

    args = parse_args()
    host = "127.0.0.1" if args.local else args.host
    uvicorn.run(app, host=host, port=args.port)


if __name__ == "__main__":
    main()
