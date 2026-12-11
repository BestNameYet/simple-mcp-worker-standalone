import json
import unittest
import asyncio
import os
import sqlite3
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import server
import job_manager
from job_manager import JobManager

from server import (
    RUNBASH_TOOL_NAME,
    _execute_runbash,
    _handle_mcp_request,
    _validate_runbash_arguments,
)


class RunbashArgumentValidationTests(unittest.TestCase):
    def assert_invalid_with_message(self, arguments, expected_error_code):
        result = _validate_runbash_arguments(arguments)
        self.assertFalse(result["valid"])
        self.assertEqual(result["status"], "failure")
        self.assertTrue(result["message"])
        self.assertEqual(result["error"]["code"], expected_error_code)
        self.assertIsNone(result["command"])

    def test_accepts_exact_nonempty_command_with_success_message(self):
        result = _validate_runbash_arguments({"$": "printf hello"})
        self.assertTrue(result["valid"])
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["command"], "printf hello")
        self.assertTrue(result["message"])
        self.assertIsNone(result["error"])

    def test_rejects_non_object(self):
        self.assert_invalid_with_message(["printf hello"], "invalid_arguments")

    def test_rejects_missing_command(self):
        self.assert_invalid_with_message({}, "missing_command")

    def test_rejects_non_string_command(self):
        self.assert_invalid_with_message({"$": 123}, "invalid_command_type")

    def test_rejects_empty_command(self):
        self.assert_invalid_with_message({"$": "  \n"}, "empty_command")

    def test_rejects_additional_properties(self):
        self.assert_invalid_with_message(
            {"$": "printf hello", "unexpected": True},
            "unexpected_properties",
        )


class MCPRequestHandlerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.manager = JobManager(Path(self.temp_dir.name) / "test.sqlite3")
        self.manager_patch = patch.object(server, "_JOB_MANAGER", self.manager)
        self.manager_patch.start()

    def tearDown(self):
        for process in list(self.manager._processes.values()):
            try:
                process.wait(timeout=4)
            except Exception:
                pass
        self.manager_patch.stop()
        self.temp_dir.cleanup()
    async def test_rejects_non_jsonrpc_request(self):
        response = await _handle_mcp_request({"method": "tools/list"})
        self.assertEqual(response["error"]["code"], -32600)

    async def test_rejects_non_object_params(self):
        response = await _handle_mcp_request(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": []}
        )
        self.assertEqual(response["error"]["code"], -32602)

    async def test_rejects_missing_tool_name(self):
        response = await _handle_mcp_request(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {}}
        )
        self.assertEqual(response["error"]["code"], -32602)

    async def test_missing_arguments_are_persisted_as_rejected_submission(self):
        response = await _handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": RUNBASH_TOOL_NAME},
            }
        )
        result = response["result"]
        self.assertTrue(result["isError"])
        structured = result["structuredContent"]
        self.assertEqual(structured["status"], "rejected")
        self.assertTrue(structured["job_id"])
        record = self.manager.get(structured["job_id"])
        self.assertEqual(record["status"], "rejected")
        self.assertEqual(json.loads(record["submitted_input_json"]), None)

    async def test_unknown_tool_is_tool_level_error(self):
        response = await _handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "not-runbash", "arguments": {}},
            }
        )
        self.assertTrue(response["result"]["isError"])

    async def test_invalid_runbash_arguments_return_validator_message(self):
        response = await _handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": RUNBASH_TOOL_NAME,
                    "arguments": {"$": " ", "extra": "rejected"},
                },
            }
        )
        result = response["result"]
        self.assertTrue(result["isError"])
        structured = result["structuredContent"]
        self.assertTrue(structured["message"])
        self.assertEqual(structured["status"], "rejected")
        self.assertTrue(structured["job_id"])
        record = self.manager.get(structured["job_id"])
        self.assertIsNotNone(record)
        self.assertEqual(record["status"], "rejected")
        self.assertEqual(record["validation_status"], "failure")
        self.assertIn("unexpected", result["content"][0]["text"])

    async def test_tools_list_advertises_same_argument_contract(self):
        response = await _handle_mcp_request(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        )
        tool = response["result"]["tools"][0]
        self.assertEqual(tool["name"], RUNBASH_TOOL_NAME)
        self.assertEqual(tool["inputSchema"]["required"], ["$"])
        self.assertEqual(tool["inputSchema"]["properties"]["$"]["minLength"], 1)
        self.assertFalse(tool["inputSchema"]["additionalProperties"])

    async def test_successful_runbash_returns_durable_job_acknowledgement(self):
        result, is_error = await _execute_runbash(
            RUNBASH_TOOL_NAME, {"$": "printf validator_test"}
        )
        self.assertFalse(is_error)
        structured = result["structuredContent"]
        self.assertEqual(structured["operation"], "submit")
        self.assertTrue(structured["job_id"])
        self.assertIn(structured["status"], {"queued", "dispatching", "running", "succeeded"})
        self.assertEqual(structured["validation"]["status"], "success")
        self.assertTrue(structured["validation"]["message"])
        self.assertEqual(structured["input"]["$"], "printf validator_test")

    async def test_job_reaches_terminal_success_and_persists_output(self):
        result, is_error = await _execute_runbash(
            RUNBASH_TOOL_NAME, {"$": "printf durable_output"}
        )
        self.assertFalse(is_error)
        job_id = result["structuredContent"]["job_id"]
        deadline = time.monotonic() + 5
        record = None
        while time.monotonic() < deadline:
            record = server._JOB_MANAGER.get(job_id)
            if record and record["status"] in {"succeeded", "failed", "timed_out", "interrupted"}:
                break
            await asyncio.sleep(0.05)
        self.assertIsNotNone(record)
        self.assertEqual(record["status"], "succeeded")
        self.assertIn("durable_output", record["stdout"])
        self.assertEqual(record["validation_message"], "runbash request validated successfully.")

    async def test_jobs_operation_returns_persisted_record(self):
        submitted, _ = await _execute_runbash(RUNBASH_TOOL_NAME, {"$": "sleep 0.2; printf lookup"})
        job_id = submitted["structuredContent"]["job_id"]
        result, is_error = await _execute_runbash(RUNBASH_TOOL_NAME, {"$": f"jobs {job_id}"})
        self.assertFalse(is_error)
        self.assertEqual(result["structuredContent"]["operation"], "jobs")
        self.assertEqual(result["structuredContent"]["job_id"], job_id)

    async def test_initial_record_failure_prevents_validation_and_dispatch(self):
        with patch.object(self.manager, "create_submission", side_effect=sqlite3.OperationalError("database unavailable")):
            with patch.object(server, "_validate_runbash_arguments") as validator:
                with patch("job_manager.subprocess.Popen") as spawn:
                    result, is_error = await _execute_runbash(
                        RUNBASH_TOOL_NAME, {"$": "printf must_not_run"}
                    )
        self.assertTrue(is_error)
        self.assertEqual(result["structuredContent"]["status"], "submission_failed")
        validator.assert_not_called()
        spawn.assert_not_called()
        self.assertNotIn("job_id", result["structuredContent"])

    async def test_received_row_is_committed_before_validator_is_called(self):
        original_validator = server._validate_runbash_arguments
        observed = {}

        def inspect_before_validation(arguments):
            with sqlite3.connect(self.manager.db_path) as db:
                row = db.execute(
                    "SELECT job_id, status, submitted_input_json FROM jobs ORDER BY created_at DESC LIMIT 1"
                ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row[1], "received")
            self.assertEqual(json.loads(row[2]), arguments)
            observed["job_id"] = row[0]
            return original_validator(arguments)

        with patch.object(server, "_validate_runbash_arguments", side_effect=inspect_before_validation):
            result, is_error = await _execute_runbash(
                RUNBASH_TOOL_NAME, {"$": "printf ordering"}
            )
        self.assertFalse(is_error)
        self.assertEqual(result["structuredContent"]["job_id"], observed["job_id"])

    async def test_invalid_non_object_arguments_get_a_durable_rejected_record(self):
        result, is_error = await _execute_runbash(RUNBASH_TOOL_NAME, ["not", "an", "object"])
        self.assertTrue(is_error)
        payload = result["structuredContent"]
        self.assertEqual(payload["status"], "rejected")
        record = self.manager.get(payload["job_id"])
        self.assertIsNotNone(record)
        self.assertEqual(record["status"], "rejected")
        self.assertEqual(json.loads(record["submitted_input_json"]), ["not", "an", "object"])

    async def test_initial_record_is_committed_before_runner_dispatch_and_launch_failure_is_persisted(self):
        def fail_after_check(args, **kwargs):
            job_id = args[args.index("--worker") + 1]
            existing = self.manager.get(job_id)
            self.assertIsNotNone(existing)
            self.assertEqual(existing["status"], "dispatching")
            raise OSError("simulated spawn failure")

        validation = _validate_runbash_arguments({"$": "printf never_started"})
        with patch("job_manager.subprocess.Popen", side_effect=fail_after_check):
            record = self.manager.submit(validation["command"], validation)
        self.assertEqual(record["status"], "failed")
        self.assertIn("simulated spawn failure", record["error_message"])
        self.assertEqual(record["validation_message"], validation["message"])

    async def test_dispatch_claim_prevents_a_second_supervisor_launch(self):
        validation = _validate_runbash_arguments({"$": "printf exactly_once_dispatch"})
        received = self.manager.create_submission({"$": "printf exactly_once_dispatch"})
        queued = self.manager.record_validation(received["job_id"], validation)
        self.assertEqual(queued["status"], "queued")
        with patch("job_manager.subprocess.Popen") as spawn:
            spawn.return_value.pid = 45678
            first = self.manager.dispatch(received["job_id"])
            second = self.manager.dispatch(received["job_id"])
        self.assertEqual(first["status"], "dispatching")
        self.assertEqual(second["status"], "dispatching")
        self.assertEqual(spawn.call_count, 1)

    async def test_sql_insert_failure_prevents_runner_dispatch(self):
        validation = _validate_runbash_arguments({"$": "printf must_not_run"})
        with patch("job_manager._connect", side_effect=sqlite3.OperationalError("database unavailable")):
            with patch("job_manager.subprocess.Popen") as spawn:
                with self.assertRaises(sqlite3.OperationalError):
                    self.manager.submit(validation["command"], validation)
                spawn.assert_not_called()

    async def test_nonzero_bash_exit_is_persisted_as_failed_job(self):
        validation = _validate_runbash_arguments({"$": "printf failure_output; exit 9"})
        record = self.manager.submit(validation["command"], validation)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            record = self.manager.get(record["job_id"])
            if record["status"] in {"succeeded", "failed", "timed_out", "interrupted"}:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["exit_code"], 9)
        self.assertIn("failure_output", record["stdout"])

    async def test_job_output_is_capped_and_truncation_is_reported(self):
        validation = _validate_runbash_arguments({"$": "printf 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'"})
        with patch.dict(os.environ, {"RUNBASH_MAX_OUTPUT_CHARS": "32"}):
            record = self.manager.submit(validation["command"], validation)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            record = self.manager.get(record["job_id"])
            if record["status"] in {"succeeded", "failed", "timed_out", "interrupted"}:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(len(record["stdout"]), 32)
        self.assertEqual(record["stdout_truncated"], 1)
        self.assertEqual(record["stdout_bytes"], 62)
        self.assertEqual(self.manager.get_output(record["job_id"])["stdout"], record["stdout"])

    async def test_normalized_database_schema_and_migration_ledger_exist(self):
        with sqlite3.connect(self.manager.db_path) as db:
            tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            migration = db.execute(
                "SELECT version,migration_id FROM schema_migrations"
            ).fetchone()
        self.assertTrue({"schema_migrations", "jobs", "job_attempts", "job_events", "job_output"} <= tables)
        self.assertEqual(migration, (1, "normalized-job-store-v1"))

    async def test_job_attempt_and_lifecycle_events_are_persisted(self):
        validation = _validate_runbash_arguments({"$": "printf normalized"})
        record = self.manager.submit(validation["command"], validation)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            record = self.manager.get(record["job_id"])
            if record["status"] in self.manager.TERMINAL:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(record["status"], "succeeded")
        self.assertEqual(len(record["attempts"]), 1)
        self.assertEqual(record["attempts"][0]["status"], "succeeded")
        event_types = [event["event_type"] for event in record["events"]]
        self.assertIn("received", event_types)
        self.assertIn("validated", event_types)
        self.assertIn("claimed", event_types)
        self.assertIn("started", event_types)
        self.assertIn("completed", event_types)

    async def test_output_segments_are_persisted_and_reconstructed(self):
        validation = _validate_runbash_arguments({"$": "printf segment_one; sleep 0.3; printf segment_two"})
        record = self.manager.submit(validation["command"], validation)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            record = self.manager.get(record["job_id"])
            if record["status"] in self.manager.TERMINAL:
                break
            await asyncio.sleep(0.05)
        output = self.manager.get_output(record["job_id"])
        self.assertEqual(output["stdout"], "segment_onesegment_two")
        with sqlite3.connect(self.manager.db_path) as db:
            segments = db.execute(
                "SELECT COUNT(*) FROM job_output WHERE job_id=? AND stream='stdout'",
                (record["job_id"],),
            ).fetchone()[0]
        self.assertGreaterEqual(segments, 1)

    async def test_stale_attempt_cannot_write_output_or_finish_job(self):
        validation = _validate_runbash_arguments({"$": "true"})
        record = self.manager.create_submission({"$": "true"})
        record = self.manager.record_validation(record["job_id"], validation)
        with patch("job_manager.subprocess.Popen") as spawn:
            spawn.return_value.pid = 99991
            record = self.manager.dispatch(record["job_id"])
        attempt = record["attempts"][0]
        self.assertFalse(self.manager.append_output(
            record["job_id"], "stale-attempt", attempt["worker_id"], "stdout", b"stale"
        ))
        self.assertFalse(self.manager._finish_attempt(
            record["job_id"], "stale-attempt", attempt["worker_id"], "succeeded", "stale"
        ))
        self.assertEqual(self.manager.get(record["job_id"])["status"], "dispatching")

    async def test_job_listing_filters_status_and_event_reads_are_paginated(self):
        rejected = self.manager.create_submission({"unexpected": True})
        self.manager.record_validation(rejected["job_id"], _validate_runbash_arguments({"unexpected": True}))
        accepted = self.manager.create_submission({"$": "true"})
        self.manager.record_validation(accepted["job_id"], _validate_runbash_arguments({"$": "true"}))
        rejected_jobs = self.manager.list_jobs(statuses=["rejected"])
        self.assertEqual([job["job_id"] for job in rejected_jobs], [rejected["job_id"]])
        first_page = self.manager.get_events(rejected["job_id"], limit=1)
        second_page = self.manager.get_events(
            rejected["job_id"], after_event_id=first_page[-1]["event_id"], limit=1
        )
        self.assertEqual(len(first_page), 1)
        self.assertEqual(len(second_page), 1)
        self.assertGreater(second_page[0]["event_id"], first_page[0]["event_id"])

    async def test_database_health_reports_integrity_and_counts(self):
        health = self.manager.database_health()
        self.assertTrue(health["ok"])
        self.assertEqual(health["integrity_check"], ["ok"])
        self.assertEqual(health["journal_mode"].lower(), "wal")
        self.assertEqual(health["synchronous"], 2)
        self.assertEqual(health["totals"]["jobs"], 0)

    async def test_wal_checkpoint_accepts_only_supported_modes(self):
        result = self.manager.checkpoint("PASSIVE")
        self.assertEqual(set(result), {"busy", "log_frames", "checkpointed_frames"})
        with self.assertRaises(ValueError):
            self.manager.checkpoint("DELETE")

    async def test_schema_migration_is_idempotent(self):
        before = self.manager.get("does-not-exist")
        self.assertIsNone(before)
        second_manager = JobManager(self.manager.db_path)
        with sqlite3.connect(self.manager.db_path) as db:
            versions = db.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
        self.assertEqual(versions, 1)
        self.assertIsNotNone(second_manager)

    async def test_foreign_keys_are_enabled_for_every_database_connection(self):
        with self.assertRaises(sqlite3.IntegrityError):
            with job_manager._connect(self.manager.db_path) as db:
                db.execute(
                    """INSERT INTO job_output(job_id,attempt_id,stream,sequence,captured_at,data,byte_count)
                       VALUES('missing-job','missing-attempt','stdout',1,'now',X'61',1)"""
                )

    async def test_attempt_lease_is_owned_and_renewable(self):
        validation = _validate_runbash_arguments({"$": "sleep 0.1"})
        record = self.manager.create_submission({"$": "sleep 0.1"})
        record = self.manager.record_validation(record["job_id"], validation)
        with patch("job_manager.subprocess.Popen") as spawn:
            spawn.return_value.pid = 99111
            record = self.manager.dispatch(record["job_id"])
        attempt = record["attempts"][0]
        self.assertTrue(self.manager.renew_lease(
            record["job_id"], attempt["attempt_id"], attempt["worker_id"]
        ))
        self.assertFalse(self.manager.renew_lease(
            record["job_id"], "wrong-attempt", attempt["worker_id"]
        ))

    async def test_lifecycle_events_are_append_only(self):
        record = self.manager.create_submission({"$": "true"})
        with self.assertRaises(sqlite3.IntegrityError):
            with sqlite3.connect(self.manager.db_path) as db:
                db.execute("UPDATE job_events SET event_type='rewritten' WHERE job_id=?", (record["job_id"],))

    async def test_recovery_preserves_dispatch_claim_with_live_lease_and_missing_pid(self):
        validation = _validate_runbash_arguments({"$": "true"})
        record = self.manager.create_submission({"$": "true"})
        record = self.manager.record_validation(record["job_id"], validation)
        with patch("job_manager.subprocess.Popen") as spawn:
            spawn.return_value.pid = 99221
            record = self.manager.dispatch(record["job_id"])
        # Simulate the small claim-to-PID-recording window.
        with job_manager._connect(self.manager.db_path) as db:
            db.execute(
                "UPDATE jobs SET runner_pid=NULL WHERE job_id=?", (record["job_id"],)
            )
            db.execute(
                "UPDATE job_attempts SET runner_pid=NULL WHERE job_id=?", (record["job_id"],)
            )
        recovered = JobManager(self.manager.db_path)
        self.assertEqual(recovered.get(record["job_id"])["status"], "dispatching")

    async def test_recovery_marks_legacy_running_job_without_owner_interrupted(self):
        legacy_path = Path(self.temp_dir.name) / "legacy-running.sqlite3"
        with sqlite3.connect(legacy_path) as db:
            db.execute(
                """CREATE TABLE jobs (
                    job_id TEXT PRIMARY KEY, command TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL, validation_status TEXT NOT NULL,
                    validation_message TEXT NOT NULL, message TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    started_at TEXT, finished_at TEXT, runner_pid INTEGER,
                    process_pid INTEGER, exit_code INTEGER, stdout TEXT NOT NULL DEFAULT '',
                    stderr TEXT NOT NULL DEFAULT '', stdout_truncated INTEGER NOT NULL DEFAULT 0,
                    stderr_truncated INTEGER NOT NULL DEFAULT 0, error TEXT
                )"""
            )
            db.execute(
                """INSERT INTO jobs(job_id,command,status,validation_status,validation_message,
                   message,created_at,updated_at) VALUES('legacy-running','sleep 30','running',
                   'success','ok','running','2026-01-01T00:00:00+00:00','2026-01-01T00:00:01+00:00')"""
            )
        migrated = JobManager(legacy_path)
        self.assertEqual(migrated.get("legacy-running")["status"], "interrupted")

    async def test_legacy_jobs_table_is_migrated_without_losing_records(self):
        legacy_path = Path(self.temp_dir.name) / "legacy.sqlite3"
        with sqlite3.connect(legacy_path) as db:
            db.execute(
                """CREATE TABLE jobs (
                    job_id TEXT PRIMARY KEY, command TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL, validation_status TEXT NOT NULL,
                    validation_message TEXT NOT NULL, message TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    started_at TEXT, finished_at TEXT, runner_pid INTEGER,
                    process_pid INTEGER, exit_code INTEGER, stdout TEXT NOT NULL DEFAULT '',
                    stderr TEXT NOT NULL DEFAULT '', stdout_truncated INTEGER NOT NULL DEFAULT 0,
                    stderr_truncated INTEGER NOT NULL DEFAULT 0, error TEXT
                )"""
            )
            db.execute(
                """INSERT INTO jobs(job_id,command,status,validation_status,validation_message,
                   message,created_at,updated_at) VALUES('legacy-id','true','succeeded',
                   'success','ok','done','2026-01-01T00:00:00+00:00','2026-01-01T00:00:01+00:00')"""
            )
        migrated = JobManager(legacy_path)
        record = migrated.get("legacy-id")
        self.assertEqual(record["status"], "succeeded")
        self.assertEqual(record["command"], "true")
        self.assertEqual(migrated.get_events("legacy-id")[0]["event_type"], "legacy_imported")

    async def test_terminal_job_cannot_be_reverted_to_running(self):
        validation = _validate_runbash_arguments({"$": "true"})
        record = self.manager.submit(validation["command"], validation)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            record = self.manager.get(record["job_id"])
            if record["status"] == "succeeded":
                break
            await asyncio.sleep(0.05)
        changed = self.manager._transition(
            record["job_id"], "running", event_type="late_update",
            fields={"message": "late update"},
        )
        self.assertFalse(changed)
        self.assertEqual(self.manager.get(record["job_id"])["status"], "succeeded")

    async def test_failed_child_returns_structured_failure_without_job(self):
        result, is_error = await _execute_runbash(RUNBASH_TOOL_NAME, {"$": "child exit 6"})
        self.assertTrue(is_error)
        payload = result["structuredContent"]
        self.assertEqual(payload["operation"], "child")
        self.assertEqual(payload["exitCode"], 6)
        self.assertEqual(payload["status"], "failed")
        self.assertEqual(payload["error"]["code"], "command_exit_nonzero")
        self.assertTrue(payload["message"])
        self.assertNotIn("job_id", payload)



    async def test_child_timeout_is_returned_as_structured_failure(self):
        result = await server._run_child_process("sleep 2", timeout=0.05)
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "timed_out")
        self.assertEqual(result["exitCode"], 124)
        self.assertEqual(result["error"]["code"], "command_timeout")

    async def test_child_output_truncation_is_explicit(self):
        with patch.object(server, "MAX_OUTPUT_CHARS", 4):
            result = await server._run_child_process("printf 123456789")
        self.assertEqual(result["stdout"], "1234")
        self.assertTrue(result["stdoutTruncated"])

    async def test_child_launch_failure_is_returned_as_manager_owned_failure_object(self):
        with patch("server.asyncio.create_subprocess_exec", side_effect=OSError("bash unavailable")):
            result, is_error = await _execute_runbash(RUNBASH_TOOL_NAME, {"$": "child printf never_started"})
        self.assertTrue(is_error)
        payload = result["structuredContent"]
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["status"], "failed")
        self.assertEqual(payload["error"]["code"], "child_launch_failure")
        self.assertIn("bash unavailable", payload["error"]["message"])
        self.assertIn("Child command execution failed", payload["message"])

    async def test_child_sse_stream_repeats_pings_until_manager_returns_envelope(self):
        from server import _stream_child_response
        expected = {"jsonrpc": "2.0", "id": 77, "result": {"content": [{"type": "text", "text": "finished"}], "isError": False}}
        payload = {"jsonrpc": "2.0", "id": 77, "method": "tools/call", "params": {"name": "runbash", "arguments": {"$": "child true"}}}

        async def delayed_manager(_payload):
            await asyncio.sleep(0.025)
            return expected

        with patch("server._CHILD_HEARTBEAT_SECONDS", 0.005), patch("server._handle_mcp_request", new=delayed_manager):
            response = await _stream_child_response(payload)
            chunks = [chunk async for chunk in response.body_iterator]
        self.assertEqual(response.media_type, "text/event-stream")
        self.assertGreaterEqual(sum("event: ping" in chunk for chunk in chunks), 2)
        self.assertIn("event: response", chunks[-1])
        self.assertIn('"id":77', chunks[-1])
        self.assertIn('"text":"finished"', chunks[-1])

    async def test_child_failure_is_wrapped_in_final_sse_jsonrpc_envelope(self):
        from server import _stream_child_response
        payload = {
            "jsonrpc": "2.0",
            "id": 91,
            "method": "tools/call",
            "params": {"name": "runbash", "arguments": {"$": "child exit 17"}},
        }
        response = await _stream_child_response(payload)
        chunks = [chunk async for chunk in response.body_iterator]
        final_event = chunks[-1]
        envelope = json.loads(final_event.split("data:", 1)[1].strip())
        self.assertEqual(envelope["id"], 91)
        self.assertTrue(envelope["result"]["isError"])
        structured = envelope["result"]["structuredContent"]
        self.assertEqual(structured["status"], "failed")
        self.assertEqual(structured["exitCode"], 17)
        self.assertEqual(structured["error"]["code"], "command_exit_nonzero")

    async def test_disconnecting_child_sse_cancels_and_awaits_manager_task(self):
        from server import _stream_child_response
        cancelled = asyncio.Event()
        payload = {"jsonrpc": "2.0", "id": 92, "method": "tools/call", "params": {"name": "runbash", "arguments": {"$": "child sleep 30"}}}

        async def waiting_manager(_payload):
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise

        with patch("server._handle_mcp_request", new=waiting_manager):
            response = await _stream_child_response(payload)
            iterator = response.body_iterator
            first_event = await anext(iterator)
            self.assertIn("event: ping", first_event)
            await asyncio.sleep(0)  # let the manager task begin before disconnecting
            await iterator.aclose()
        self.assertTrue(cancelled.is_set())

    async def test_child_timeout_returns_structured_timeout_and_cleans_up(self):
        result = await server._run_child_process("sleep 5", timeout=0.05)
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "timed_out")
        self.assertEqual(result["exitCode"], 124)
        self.assertEqual(result["error"]["code"], "command_timeout")

    async def test_cancelling_child_supervisor_terminates_its_process_group(self):
        if os.name == "nt":
            self.skipTest("/proc process-state verification is Linux-specific")
        with tempfile.TemporaryDirectory() as directory:
            pid_file = Path(directory) / "child.pid"
            command = f"echo {chr(36) * 2} > '{pid_file}'; exec sleep 30"
            task = asyncio.create_task(server._run_child_process(command, timeout=60))
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if pid_file.exists() and pid_file.read_text().strip():
                    break
                await asyncio.sleep(0.01)
            self.assertTrue(pid_file.exists() and pid_file.read_text().strip(), "child process did not start")
            child_pid = int(pid_file.read_text().strip())
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=3)

            try:
                state = Path(f"/proc/{child_pid}/stat").read_text().split()[2]
            except FileNotFoundError:
                state = None
            self.assertIn(state, (None, "Z"), "cancelled child process was left running")

    async def test_child_output_is_bounded_and_truncation_is_reported(self):
        with patch("server.MAX_OUTPUT_CHARS", 32):
            result = await server._run_child_process("printf 'x%.0s' {1..200}")
        self.assertTrue(result["ok"])
        self.assertLessEqual(len(result["stdout"].encode("utf-8")), 32)
        self.assertTrue(result["stdoutTruncated"])

    async def test_child_invalid_utf8_is_replaced_and_reported(self):
        result = await server._run_child_process(r"printf '\377'")
        self.assertTrue(result["ok"])
        self.assertIn("�", result["stdout"])
        self.assertIn({"code": "invalid_utf8_replaced", "stream": "stdout"}, result["outputWarnings"])

    async def test_child_operation_does_not_create_job_record(self):
        before = server._JOB_MANAGER
        result, is_error = await _execute_runbash(RUNBASH_TOOL_NAME, {"$": "child printf child_output"})
        self.assertFalse(is_error)
        self.assertEqual(result["structuredContent"]["operation"], "child")
        self.assertIn("child_output", result["structuredContent"]["stdout"])
        self.assertEqual(before.get(result["structuredContent"].get("job_id", "")), None)




class FullRunEndpointAndContractTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.manager = JobManager(Path(self.temp_dir.name) / "full_run.sqlite3")
        self.manager_patch = patch.object(server, "_JOB_MANAGER", self.manager)
        self.manager_patch.start()

    def tearDown(self):
        for process in list(self.manager._processes.values()):
            try:
                process.wait(timeout=4)
            except Exception:
                pass
        self.manager_patch.stop()
        self.temp_dir.cleanup()

    async def test_health_endpoint_returns_service_and_tools(self):
        response = await server.health()
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.body.decode("utf-8"))
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["service"], "simple-mcp-server")
        self.assertEqual(payload["tools"], [RUNBASH_TOOL_NAME])
        self.assertIn("timestamp", payload)

    async def test_mcp_endpoint_rejects_malformed_json_and_handles_protocol_methods(self):
        class DummyRequest:
            def __init__(self, raw_body: bytes):
                self._raw_body = raw_body

            async def json(self):
                return json.loads(self._raw_body.decode("utf-8"))

        bad_response = await server.mcp_endpoint(DummyRequest(b"{not-valid-json"))
        self.assertEqual(bad_response.status_code, 400)
        bad_payload = json.loads(bad_response.body.decode("utf-8"))
        self.assertEqual(bad_payload["error"]["code"], -32700)

        init_response = await server.mcp_endpoint(
            DummyRequest(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 201,
                        "method": "initialize",
                        "params": {"protocolVersion": "2025-03-26"},
                    }
                ).encode("utf-8")
            )
        )
        self.assertEqual(init_response.status_code, 200)
        init_payload = json.loads(init_response.body.decode("utf-8"))
        self.assertEqual(init_payload["id"], 201)
        self.assertEqual(init_payload["result"]["serverInfo"]["name"], "simple-mcp-server")

        ping_response = await server.mcp_endpoint(
            DummyRequest(json.dumps({"jsonrpc": "2.0", "id": 202, "method": "ping"}).encode("utf-8"))
        )
        self.assertEqual(ping_response.status_code, 200)
        self.assertEqual(json.loads(ping_response.body.decode("utf-8"))["result"], {})

        missing_method = await _handle_mcp_request(
            {"jsonrpc": "2.0", "id": 203, "method": "nonexistent/method"}
        )
        self.assertEqual(missing_method["error"]["code"], -32601)

    async def test_unknown_job_lookup_returns_not_found_without_creating_job(self):
        before_count = self.manager.database_health()["totals"]["jobs"]
        result, is_error = await _execute_runbash(RUNBASH_TOOL_NAME, {"$": "jobs job-does-not-exist"})
        self.assertTrue(is_error)
        structured = result["structuredContent"]
        self.assertEqual(structured["operation"], "jobs")
        self.assertEqual(structured["status"], "not_found")
        self.assertEqual(self.manager.database_health()["totals"]["jobs"], before_count)

    async def test_failed_job_does_not_automatically_retry(self):
        validation = _validate_runbash_arguments({"$": "exit 42"})
        with patch("job_manager.subprocess.Popen") as spawn:
            proc_mock = unittest.mock.MagicMock()
            proc_mock.pid = 88442
            proc_mock.returncode = 42
            proc_mock.stdout = None
            proc_mock.stderr = None
            proc_mock.poll.return_value = 42
            proc_mock.wait.return_value = 42
            spawn.return_value = proc_mock

            record = self.manager.submit(validation["command"], validation)
            attempt = record["attempts"][0]
            self.assertTrue(self.manager.start_attempt(record["job_id"], attempt["attempt_id"], attempt["worker_id"]))
            self.assertTrue(
                self.manager._finish_attempt(
                    record["job_id"],
                    attempt["attempt_id"],
                    attempt["worker_id"],
                    "failed",
                    "exit 42",
                    exit_code=42,
                )
            )
        self.assertEqual(spawn.call_count, 1)
        final_record = self.manager.get(record["job_id"])
        self.assertEqual(final_record["status"], "failed")
        self.assertEqual(len(final_record["attempts"]), 1)

if __name__ == "__main__":
    unittest.main()
