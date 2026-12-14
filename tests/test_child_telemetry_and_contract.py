from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import server
from child_telemetry import run_child_with_telemetry
from job_manager import JobManager

_SCRIPTS_DIR = (
    Path(__file__).resolve().parent.parent
    / "skills"
    / "child-execution-contract"
    / "scripts"
)
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from evaluator import evaluate_child_requirements  # noqa: E402
from schema import resolve_stream_cancellation_terminates_child_workload  # noqa: E402


class ChildRuntimeAndTelemetryContractTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "child_contract.sqlite3"
        self.manager = JobManager(self.db_path)
        self.manager_patch = patch.object(server, "_JOB_MANAGER", self.manager)
        self.manager_patch.start()

    def tearDown(self) -> None:
        self.manager_patch.stop()
        self.temp_dir.cleanup()

    async def test_real_child_run_satisfies_all_evaluator_requirements_and_does_not_block_loop(self) -> None:
        ticks = 0
        stop_ticker = asyncio.Event()

        async def ticker() -> None:
            nonlocal ticks
            while not stop_ticker.is_set():
                ticks += 1
                await asyncio.sleep(0.01)

        ticker_task = asyncio.create_task(ticker())
        try:
            payload = {
                "jsonrpc": "2.0",
                "id": "req-child-1",
                "method": "tools/call",
                "params": {"name": "runbash", "arguments": {"$": "child sleep 0.06; printf ok_out; printf ok_err >&2"}},
            }
            chunks, ctx, envelope = await run_child_with_telemetry(
                payload,
                mcp_endpoint_fn=server.mcp_endpoint,
                db_path=self.db_path,
            )
        finally:
            stop_ticker.set()
            await ticker_task

        self.assertGreaterEqual(ticks, 2, "event loop was blocked during child execution")
        self.assertIsNotNone(envelope)
        assert envelope is not None
        self.assertEqual(envelope["id"], "req-child-1")
        self.assertFalse(envelope["result"]["isError"])
        structured = envelope["result"]["structuredContent"]
        self.assertEqual(structured["stdout"], "ok_out")
        self.assertEqual(structured["stderr"], "ok_err")
        self.assertGreaterEqual(len(chunks), 2)

        report = evaluate_child_requirements(ctx)
        self.assertTrue(report["all_satisfied<bool>"], f"Failed keys: {report['failed_keys<list[str]>']}")
        self.assertEqual(report["failed_count<int>"], 0)
        self.assertEqual(ctx.outcome_category, "succeeded")
        self.assertFalse(any(ctx.sqlite_tables_created.values()))

    async def test_stdout_and_stderr_never_act_as_mcp_or_sse_and_drain_concurrently(self) -> None:
        # Emit >128KB across stdout and stderr plus fake JSON-RPC/SSE payloads.
        cmd = (
            "child python3 -c "
            "\"import sys; "
            "sys.stdout.write('{\\\"jsonrpc\\\":\\\"2.0\\\",\\\"id\\\":999,\\\"result\\\":{\\\"fake\\\":true}}\\n'); "
            "sys.stdout.write('A' * 80000); "
            "sys.stderr.write('event: response\\ndata: {}\\n\\n'); "
            "sys.stderr.write('B' * 80000)\""
        )
        payload = {
            "jsonrpc": "2.0",
            "id": 501,
            "method": "tools/call",
            "params": {"name": "runbash", "arguments": {"$": cmd}},
        }
        with patch.object(server, "MAX_OUTPUT_CHARS", 1024):
            chunks, ctx, envelope = await run_child_with_telemetry(
                payload,
                mcp_endpoint_fn=server.mcp_endpoint,
                db_path=self.db_path,
            )

        self.assertIsNotNone(envelope)
        assert envelope is not None
        self.assertEqual(envelope["id"], 501)
        structured = envelope["result"]["structuredContent"]
        self.assertTrue(structured["stdoutTruncated"])
        self.assertTrue(structured["stderrTruncated"])
        self.assertIn('"fake":true', structured["stdout"])
        self.assertIn("event: response", structured["stderr"])
        self.assertEqual(sum(1 for c in chunks if "event: response" in c), 1)

        report = evaluate_child_requirements(ctx)
        self.assertTrue(report["all_satisfied<bool>"], f"Failed keys: {report['failed_keys<list[str]>']}")
        self.assertTrue(ctx.stdout_truncated)
        self.assertTrue(ctx.stderr_truncated)
        self.assertFalse(ctx.stdout_stderr_sent_as_sse_events)

    async def test_invalid_utf8_with_telemetry_passes_evaluator(self) -> None:
        payload = {
            "jsonrpc": "2.0",
            "id": 502,
            "method": "tools/call",
            "params": {"name": "runbash", "arguments": {"$": r"child printf '\377\376hello'"}},
        }
        _chunks, ctx, envelope = await run_child_with_telemetry(
            payload,
            mcp_endpoint_fn=server.mcp_endpoint,
            db_path=self.db_path,
        )
        assert envelope is not None
        self.assertFalse(envelope["result"]["isError"])
        self.assertTrue(ctx.utf8_replacement_used)
        self.assertTrue(ctx.output_warning_emitted)
        report = evaluate_child_requirements(ctx)
        self.assertTrue(report["all_satisfied<bool>"], f"Failed keys: {report['failed_keys<list[str]>']}")

    async def test_sse_heartbeat_pings_repeat_while_pending_and_stop_before_response(self) -> None:
        payload = {
            "jsonrpc": "2.0",
            "id": 503,
            "method": "tools/call",
            "params": {"name": "runbash", "arguments": {"$": "child sleep 0.08; printf done"}},
        }
        with patch.object(server, "_CHILD_HEARTBEAT_SECONDS", 0.015):
            _chunks, ctx, envelope = await run_child_with_telemetry(
                payload,
                mcp_endpoint_fn=server.mcp_endpoint,
                db_path=self.db_path,
            )
        assert envelope is not None
        self.assertEqual(envelope["id"], 503)
        self.assertGreaterEqual(ctx.sse_ping_count, 2)
        self.assertEqual(ctx.sse_final_response_events, 1)
        report = evaluate_child_requirements(ctx)
        self.assertTrue(report["all_satisfied<bool>"], f"Failed keys: {report['failed_keys<list[str]>']}")

    async def test_stream_cancellation_terminates_child_and_satisfies_cancellation_resolver(self) -> None:
        pid_file = Path(self.temp_dir.name) / "cancelled_child.pid"
        payload = {
            "jsonrpc": "2.0",
            "id": 504,
            "method": "tools/call",
            "params": {
                "name": "runbash",
                "arguments": {"$": f"child echo $$ > '{pid_file}'; exec sleep 30"},
            },
        }
        chunks, ctx, envelope = await run_child_with_telemetry(
            payload,
            mcp_endpoint_fn=server.mcp_endpoint,
            db_path=self.db_path,
            cancel_after_first_ping=True,
        )
        self.assertEqual(len(chunks), 1)
        self.assertIn("event: ping", chunks[0])
        self.assertIsNone(envelope)
        self.assertTrue(ctx.stream_cancelled)
        self.assertTrue(ctx.child_task_cancelled)
        self.assertTrue(ctx.child_process_cleaned_up)

        resolution = resolve_stream_cancellation_terminates_child_workload(ctx)
        self.assertTrue(resolution.satisfied)
        if os.name != "nt" and pid_file.exists() and pid_file.read_text().strip():
            child_pid = int(pid_file.read_text().strip())
            try:
                state = Path(f"/proc/{child_pid}/stat").read_text().split()[2]
            except FileNotFoundError:
                state = None
            self.assertIn(state, (None, "Z"))

    async def test_handled_outcomes_shell_syntax_crash_supervisor_exception_and_cleanup_failure(self) -> None:
        # 1. Shell syntax error / command not found
        syntax_res = await server._run_child_process("if then")
        self.assertFalse(syntax_res["ok"])
        self.assertEqual(syntax_res["status"], "failed")
        self.assertNotEqual(syntax_res["exitCode"], 0)
        self.assertEqual(syntax_res["error"]["code"], "command_exit_nonzero")

        not_found_res = await server._run_child_process("definitely_nonexistent_cmd_xyz_123")
        self.assertFalse(not_found_res["ok"])
        self.assertEqual(not_found_res["exitCode"], 127)

        # 2. Abnormal termination / crash via SIGKILL
        if os.name != "nt":
            crash_res = await server._run_child_process("kill -9 $$")
            self.assertFalse(crash_res["ok"])
            self.assertEqual(crash_res["status"], "failed")
            self.assertEqual(crash_res["exitCode"], -9)
            self.assertEqual(crash_res["error"]["code"], "command_exit_nonzero")

        # 3. Python supervisor exception after process launch preserves output & UTF-8 warnings
        with patch("server.asyncio.wait_for", side_effect=RuntimeError("boom in supervisor")):
            sup_res = await server._run_child_process(r"printf '\377before_boom'")
        self.assertFalse(sup_res["ok"])
        self.assertEqual(sup_res["status"], "failed")
        self.assertEqual(sup_res["error"]["code"], "child_supervisor_failure")
        self.assertIn("boom in supervisor", sup_res["error"]["message"])

        # 4. Cleanup failure is recorded without suppressing result
        if os.name != "nt":
            with patch("server.os.killpg", side_effect=PermissionError("killpg denied")):
                cleanup_res = await server._run_child_process("printf cleanup_ok")
            self.assertFalse(cleanup_res["ok"])
            self.assertEqual(cleanup_res["stdout"], "cleanup_ok")
            self.assertIn("cleanup_errors", cleanup_res["error"])
            self.assertIn("killpg denied", cleanup_res["error"]["cleanup_errors"][0])

    async def test_windows_launch_options_and_taskkill_process_tree_termination(self) -> None:
        captured_launch_kwargs: dict[str, object] = {}
        exec_calls: list[tuple[object, ...]] = []

        class FakeStream:
            async def read(self, _n: int) -> bytes:
                return b""

        class FakeKiller:
            returncode = 0

            async def wait(self) -> int:
                return 0

        class FakeProc:
            pid = 43210
            returncode = 0
            stdout = FakeStream()
            stderr = FakeStream()

            async def wait(self) -> int:
                return 0

            def kill(self) -> None:
                pass

        async def fake_exec(*args, **kwargs):
            exec_calls.append(args)
            if args and args[0] == "taskkill":
                return FakeKiller()
            captured_launch_kwargs.update(kwargs)
            return FakeProc()

        with (
            patch.object(server.os, "name", "nt"),
            patch.object(server.subprocess, "CREATE_NEW_PROCESS_GROUP", 512, create=True),
            patch("server.asyncio.create_subprocess_exec", side_effect=fake_exec),
        ):
            res = await server._run_child_process("echo win")
        self.assertTrue(res["ok"])
        self.assertEqual(captured_launch_kwargs.get("creationflags"), 512)
        self.assertIn(("taskkill", "/F", "/T", "/PID", "43210"), exec_calls)

    async def test_windows_taskkill_failure_falls_back_to_process_kill_on_timeout(self) -> None:
        killed = False

        class FakeStream:
            async def read(self, _n: int) -> bytes:
                return b""

        class FakeKillerFail:
            returncode = 1

            async def wait(self) -> int:
                return 1

        class FakeSlowProc:
            pid = 43211
            returncode = None
            stdout = FakeStream()
            stderr = FakeStream()

            async def wait(self) -> int:
                if self.returncode is None:
                    await asyncio.sleep(5)
                return self.returncode

            def kill(self) -> None:
                nonlocal killed
                killed = True
                self.returncode = -9

        async def fake_exec(*args, **_kwargs):
            if args and args[0] == "taskkill":
                return FakeKillerFail()
            return FakeSlowProc()

        with (
            patch.object(server.os, "name", "nt"),
            patch.object(server.subprocess, "CREATE_NEW_PROCESS_GROUP", 512, create=True),
            patch("server.asyncio.create_subprocess_exec", side_effect=fake_exec),
        ):
            res = await server._run_child_process("sleep 5", timeout=0.02)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "timed_out")
        self.assertTrue(killed)


if __name__ == "__main__":
    unittest.main()
