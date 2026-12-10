from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
import subprocess
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import uvicorn

app = FastAPI(title="Simple MCP Server", version="0.1.0")

RUNBASH_TOOL_NAME = "runbash"
DEFAULT_TIMEOUT_SECONDS = 300.0

_TOOLS: list[dict[str, Any]] = [
    {
        "name": RUNBASH_TOOL_NAME,
        "description": "Execute a bash command line on the local host using {\"$\": \"<command>\"}.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "$": {
                    "type": "string",
                    "description": "Bash command line to execute via bash -c.",
                },
            },
            "required": ["$"],
            "additionalProperties": False,
        },
    }
]


def _run_bash_command(
    command: str,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run a bash command line via bash -c and return structured output."""
    if not isinstance(command, str) or not command.strip():
        return {
            "ok": False,
            "exitCode": 2,
            "stdout": "",
            "stderr": "Missing or empty '$' command string.",
        }

    try:
        proc = subprocess.run(
            ["bash", "-c", command],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {
            "ok": proc.returncode == 0,
            "exitCode": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
        }
    except subprocess.TimeoutExpired as exc:
        stdout_val = exc.stdout if isinstance(exc.stdout, str) else ""
        stderr_val = exc.stderr if isinstance(exc.stderr, str) else ""
        timeout_msg = f"Command timed out after {timeout}s."
        combined_stderr = f"{stderr_val}\n{timeout_msg}".strip()
        return {
            "ok": False,
            "exitCode": 124,
            "stdout": stdout_val,
            "stderr": combined_stderr,
        }
    except Exception as exc:
        return {
            "ok": False,
            "exitCode": 1,
            "stdout": "",
            "stderr": f"{type(exc).__name__}: {exc}",
        }


async def _execute_runbash(name: str, arguments: dict[str, Any] | None) -> tuple[dict[str, Any], bool]:
    """Execute the sole 'runbash' tool with {\"$\": \"<string>\"} arguments."""
    if name != RUNBASH_TOOL_NAME:
        return (
            {
                "content": [{"type": "text", "text": f"Unknown tool: {name}. Only '{RUNBASH_TOOL_NAME}' is exposed."}],
                "isError": True,
            },
            True,
        )

    args = arguments if isinstance(arguments, dict) else {}
    command = args.get("$")
    if not isinstance(command, str):
        return (
            {
                "content": [{"type": "text", "text": "Invalid arguments: expected {\"$\": \"<string>\"}."}],
                "isError": True,
            },
            True,
        )

    exec_result = await asyncio.to_thread(_run_bash_command, command)
    formatted_text = json.dumps(exec_result, indent=2)
    is_err = not bool(exec_result.get("ok"))
    return (
        {
            "content": [{"type": "text", "text": formatted_text}],
            "structuredContent": exec_result,
            "isError": is_err,
        },
        is_err,
    )


def _rpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err_obj: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err_obj["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err_obj}


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse(
        {
            "status": "ok",
            "service": "simple-mcp-server",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tools": [RUNBASH_TOOL_NAME],
        }
    )


@app.post("/mcp")
async def mcp_endpoint(request: Request) -> JSONResponse:
    try:
        payload = await request.json()
    except Exception as exc:
        return JSONResponse(_rpc_error(None, -32700, "Parse error", str(exc)), status_code=400)

    if not isinstance(payload, dict):
        return JSONResponse(_rpc_error(None, -32600, "Invalid Request"), status_code=400)

    req_id = payload.get("id")
    method = payload.get("method")
    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}

    if method == "initialize":
        client_version = params.get("protocolVersion") or "2025-03-26"
        return JSONResponse(
            _rpc_result(
                req_id,
                {
                    "protocolVersion": client_version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "simple-mcp-server", "version": "0.1.0"},
                },
            )
        )

    if method == "notifications/initialized":
        return JSONResponse(_rpc_result(req_id, {}))

    if method == "ping":
        return JSONResponse(_rpc_result(req_id, {}))

    if method == "tools/list":
        return JSONResponse(_rpc_result(req_id, {"tools": _TOOLS}))

    if method == "tools/call":
        tool_name = params.get("name")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if not isinstance(tool_name, str) or not tool_name:
            return JSONResponse(_rpc_error(req_id, -32602, "Invalid params: missing tool 'name'"))
        tool_result, _ = await _execute_runbash(tool_name, arguments)
        return JSONResponse(_rpc_result(req_id, tool_result))

    return JSONResponse(_rpc_error(req_id, -32601, f"Method not found: {method}"))


def parse_args() -> argparse.Namespace:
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
    args = parse_args()
    host = "127.0.0.1" if args.local else args.host
    uvicorn.run(app, host=host, port=args.port)


if __name__ == "__main__":
    main()
