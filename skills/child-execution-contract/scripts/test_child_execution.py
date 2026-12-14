#!/usr/bin/env python3
"""Tests for the child-execution-contract resolver schema and evaluator."""

from __future__ import annotations

import unittest

from evaluator import evaluate_child_requirements
from schema import ChildProcessExecutionContext


class ChildExecutionContractTests(unittest.TestCase):
    def test_passing_child_context_satisfies_all_requirements(self) -> None:
        ctx = ChildProcessExecutionContext(
            request_id=42,
            command="pwd && ls -la",
            sse_ping_count=2,
            sse_heartbeat_interval_sec=10.0,
            sse_final_response_events=1,
        )
        report = evaluate_child_requirements(ctx)
        self.assertTrue(report["all_satisfied<bool>"])
        self.assertEqual(report["failed_count<int>"], 0)
        self.assertEqual(report["failed_keys<list[str]>"], [])

    def test_sqlite_row_and_cancelled_stream_without_cleanup_fail(self) -> None:
        ctx = ChildProcessExecutionContext(
            request_id="req-99",
            command="sleep 30",
            sqlite_tables_created={
                "jobs": True,
                "job_attempts": False,
                "job_events": False,
                "job_output": False,
            },
            stream_cancelled=True,
            child_task_cancelled=False,
            child_process_cleaned_up=False,
        )
        report = evaluate_child_requirements(ctx)
        self.assertFalse(report["all_satisfied<bool>"])
        self.assertIn("no_durable_job_id_or_sqlite_rows", report["failed_keys<list[str]>"])
        self.assertIn(
            "stream_cancellation_terminates_child_workload",
            report["failed_keys<list[str]>"],
        )


if __name__ == "__main__":
    unittest.main()
