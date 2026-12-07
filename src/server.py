from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import sys
import types
from typing import Any
from urllib.parse import parse_qs

_REPO_ROOT = Path(__file__).resolve().parent.parent
_WORKSPACES_DIR = _REPO_ROOT / "workspaces"
_STATEFUL_TERMINAL_DIR = _WORKSPACES_DIR / "stateful-terminal"

if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
if str(_STATEFUL_TERMINAL_DIR) not in sys.path:
    sys.path.insert(0, str(_STATEFUL_TERMINAL_DIR))

if "workspaces" not in sys.modules:
    _ws_pkg = types.ModuleType("workspaces")
    _ws_pkg.__path__ = [str(_WORKSPACES_DIR)]
    sys.modules["workspaces"] = _ws_pkg

_pkg_name = "workspaces.stateful_terminal"
if _pkg_name not in sys.modules:
    _st_pkg = types.ModuleType(_pkg_name)
    _st_pkg.__path__ = [str(_STATEFUL_TERMINAL_DIR)]
    sys.modules[_pkg_name] = _st_pkg

_engine_name = "workspaces.stateful_terminal.runtime_engine"
if _engine_name not in sys.modules:
    _engine_path = _STATEFUL_TERMINAL_DIR / "runtime_engine.py"
    _spec = importlib.util.spec_from_file_location(_engine_name, str(_engine_path))
    if _spec is not None and _spec.loader is not None:
        _mod = importlib.util.module_from_spec(_spec)
        sys.modules[_engine_name] = _mod
        _spec.loader.exec_module(_mod)

_runtime_mod = sys.modules[_engine_name]

RuntimeEngineError = getattr(
    _runtime_mod,
    "RuntimeEngineError",
    getattr(_runtime_mod, "RuntimeErrorState", RuntimeError),
)
execute_tool_call = getattr(
    _runtime_mod,
    "execute_tool_call",
    getattr(_runtime_mod, "run_tool", getattr(_runtime_mod, "execute", None)),
)
get_runtime_status = getattr(
    _runtime_mod,
    "get_runtime_status",
    lambda: {"status": "ready", "module": _engine_name},
)

if not callable(execute_tool_call):
    def execute_tool_call(action_name: str, params: dict[str, Any]) -> Any:
        for fn_name in ("execute_tool_call", "run_tool", "execute", "handle_call", "dispatch"):
            fn = getattr(_runtime_mod, fn_name, None)
            if callable(fn):
                return fn(action_name, params)
        return {"action": action_name, "parameters": params, "available_attrs": dir(_runtime_mod)}


def _json_response(handler: BaseHTTPRequestHandler, status: int, payload: dict[str, Any]) -> None:
    raw = json.dumps(payload).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(raw)))
    handler.end_headers()
    handler.wfile.write(raw)


def _make_handler() -> type[BaseHTTPRequestHandler]:
    class McpHttpHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            sys.stdout.write("[MCP] " + (format % args) + "\n")
            sys.stdout.flush()

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path in ("/health", "/status"):
                status_data = get_runtime_status() if callable(get_runtime_status) else {"status": "ready"}
                _json_response(self, 200, {"ok": True, "runtime": status_data})
                return
            _json_response(self, 404, {"ok": False, "error": f"Not found: {path}"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body.strip() else {}
            except Exception as exc:
                _json_response(self, 400, {"ok": False, "error": f"Invalid JSON: {exc}"})
                return

            if not isinstance(body, dict):
                _json_response(self, 400, {"ok": False, "error": "Request body must be a JSON object"})
                return

            action_name = body.get("action") or body.get("tool") or body.get("name") or ""
            params = body.get("parameters") or body.get("arguments") or body.get("params") or {}
            if not isinstance(params, dict):
                params = {}

            query = parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
            if not action_name and "action" in query:
                action_name = query["action"][0]

            try:
                if action_name in ("", "ping", "health", "status"):
                    status_data = get_runtime_status() if callable(get_runtime_status) else {"status": "ready"}
                    _json_response(self, 200, {"ok": True, "action": action_name or "ping", "runtime": status_data})
                    return
                if action_name == "echo":
                    _json_response(self, 200, {"ok": True, "action": "echo", "message": params.get("message", "")})
                    return
                result = execute_tool_call(action_name, params)
                _json_response(self, 200, {"ok": True, "action": action_name, "result": result})
            except RuntimeEngineError as exc:
                _json_response(self, 400, {"ok": False, "action": action_name, "error": str(exc)})
            except Exception as exc:
                _json_response(self, 500, {"ok": False, "action": action_name, "error": str(exc)})

    return McpHttpHandler


def main() -> None:
    host = os.environ.get("MCP_HOST") or os.environ.get("HOST") or "0.0.0.0"
    raw_port = os.environ.get("MCP_PORT") or os.environ.get("PORT") or "8765"
    port = int(raw_port)
    server = ThreadingHTTPServer((host, port), _make_handler())
    sys.stdout.write(f"Listening on http://{host}:{port}\n")
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
