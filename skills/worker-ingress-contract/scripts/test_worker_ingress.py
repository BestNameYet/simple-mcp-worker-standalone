#!/usr/bin/env python3
"""Tests for the worker-ingress-contract resolver schema and evaluator."""

from __future__ import annotations

import unittest

from evaluator import evaluate_worker_ingress_requirements
from schema import WorkerIngressContext


class WorkerIngressContractTests(unittest.TestCase):
    def test_passing_json_and_child_sse_contexts(self) -> None:
        durable_ctx = WorkerIngressContext(
            command="ls -la",
            is_child_command=False,
            accept_header="application/json",
        )
        durable_report = evaluate_worker_ingress_requirements(durable_ctx)
        self.assertTrue(durable_report["all_satisfied<bool>"])
        self.assertEqual(durable_report["total_checked<int>"], 8)
        self.assertEqual(durable_report["failed_count<int>"], 0)

        child_ctx = WorkerIngressContext(
            command="child pwd",
            is_child_command=True,
            accept_header="text/event-stream",
        )
        child_report = evaluate_worker_ingress_requirements(child_ctx)
        self.assertTrue(child_report["all_satisfied<bool>"])
        self.assertEqual(child_report["failed_count<int>"], 0)

    def test_invalid_accept_header_and_stateful_worker_fail(self) -> None:
        bad_ctx = WorkerIngressContext(
            command="child sleep 10",
            is_child_command=True,
            accept_header="application/json",
            spawns_local_os_process=True,
            maintains_independent_job_status=True,
            preserves_structured_content=False,
        )
        report = evaluate_worker_ingress_requirements(bad_ctx)
        self.assertFalse(report["all_satisfied<bool>"])
        self.assertEqual(report["failed_count<int>"], 4)
        self.assertEqual(
            report["failed_keys<list[str]>"],
            [
                "sse_accept_header_for_child_only",
                "no_local_worker_os_process",
                "no_independent_worker_job_status",
                "preserves_backend_mcp_result_fields",
            ],
        )


if __name__ == "__main__":
    unittest.main()
