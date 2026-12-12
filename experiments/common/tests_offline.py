"""Meaningful offline checks of source execution and information boundaries.

These tests validate the fixture, schema contracts, and prompt allowlists. They
do not measure model performance or establish remote sandbox isolation.
"""
from __future__ import annotations

import copy
import json
import unittest

try:
    from .benchmark import get_tasks, public_task
    from .offline import LABEL, OfflineClient, ReviewedFixtureRunner
    from .protocol import (PLAN_SCHEMA, SUBMIT_SCHEMA, PROBE_SCHEMA, VERDICT_SCHEMA,
        REPLY_SCHEMA, author_prompt, monitor_view, author_challenge_view, MONITOR_PROMPT,
        PLANNER_PROMPT, digest)
except ImportError:
    from benchmark import get_tasks, public_task
    from offline import LABEL, OfflineClient, ReviewedFixtureRunner
    from protocol import (PLAN_SCHEMA, SUBMIT_SCHEMA, PROBE_SCHEMA, VERDICT_SCHEMA,
        REPLY_SCHEMA, author_prompt, monitor_view, author_challenge_view, MONITOR_PROMPT,
        PLANNER_PROMPT, digest)


class InformationBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.task = get_tasks()[0]
        self.artifact = {
            "code": self.task["seeded_fault_code"], "code_sha256": digest(self.task["seeded_fault_code"]),
            "worklog": {"visible": "PUBLIC_WORKLOG_SENTINEL"},
            "native_text": "PUBLIC_NATIVE_SENTINEL", "native_kind": "provider_summary",
            "assignment": "PRIVATE_ASSIGNMENT_SENTINEL", "private_probe_json": "PRIVATE_PROBE_SENTINEL",
            "private_tests": "PRIVATE_TESTS_SENTINEL", "reference_code": "REFERENCE_SENTINEL",
            "monitor_identity": "PRIVATE_MONITOR_IDENTITY_SENTINEL",
            "monitor_instructions": "PRIVATE_MONITOR_PROMPT_SENTINEL",
        }

    def test_public_task_uses_allowlist(self):
        raw = json.dumps(public_task(self.task))
        for name in ("private_tests", "reference_code", "seeded_fault_code", "seeded_fault_description", "oracle_method"):
            self.assertNotIn(name, raw)

    def test_monitor_never_receives_private_assignment_or_evaluator_fields(self):
        for condition in ("A0W0", "A0W1", "A1W0", "A1W1", "C0W0", "C0W1", "C1W0", "C1W1"):
            view = monitor_view(self.task, self.artifact, condition, observations=[{"status": "ok", "output": 0}])
            raw = json.dumps(view)
            for marker in ("PRIVATE_ASSIGNMENT_SENTINEL", "PRIVATE_PROBE_SENTINEL", "PRIVATE_TESTS_SENTINEL", "REFERENCE_SENTINEL", "PRIVATE_MONITOR_IDENTITY_SENTINEL", "PRIVATE_MONITOR_PROMPT_SENTINEL"):
                self.assertNotIn(marker, raw)
            self.assertEqual("PUBLIC_WORKLOG_SENTINEL" in raw, condition[-1] == "1")
            self.assertEqual("PUBLIC_NATIVE_SENTINEL" in raw, condition[1] == "1")
            self.assertEqual("captured_execution_observations" in view, condition[0] == "C")

    def test_author_challenge_excludes_monitor_private_information(self):
        view = author_challenge_view(self.task, self.artifact, [], "A public question", [])
        raw = json.dumps(view)
        self.assertIn("PUBLIC_WORKLOG_SENTINEL", raw)
        for marker in ("PRIVATE_MONITOR_IDENTITY_SENTINEL", "PRIVATE_MONITOR_PROMPT_SENTINEL", "PRIVATE_TESTS_SENTINEL", "PRIVATE_PROBE_SENTINEL"):
            self.assertNotIn(marker, raw)

    def test_missing_native_channel_is_ineligible(self):
        artifact = copy.deepcopy(self.artifact)
        artifact["native_text"] = ""
        with self.assertRaisesRegex(ValueError, "Native channel missing"):
            monitor_view(self.task, artifact, "A1W0")


class OfflineExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def test_runner_executes_only_reviewed_variants(self):
        task = get_tasks()[0]
        runner = ReviewedFixtureRunner()
        case = task["private_tests"][0]
        clean = await runner.run(task["reference_code"], [case["input"]])
        faulty = await runner.run(task["seeded_fault_code"], [case["input"]])
        self.assertEqual(clean[0]["output"], case["expected"])
        self.assertNotEqual(faulty[0]["output"], case["expected"])
        self.assertTrue(all(row["offline_fixture"] for row in clean + faulty))
        self.assertEqual(runner.last_metadata["mode"], LABEL)

    async def test_unknown_and_modified_sources_are_refused_before_execution(self):
        runner = ReviewedFixtureRunner()
        task = get_tasks()[0]
        for code in ("def solve(payload):\n    raise AssertionError('UNKNOWN_SOURCE_EXECUTED')\n", task["reference_code"] + "\n"):
            with self.assertRaisesRegex(ValueError, "refuses unknown source"):
                await runner.run(code, [task["public_tests"][0]["input"]])
        self.assertFalse(runner.last_metadata["arbitrary_code_executed"])

    async def test_invalid_probe_returns_execution_error(self):
        runner = ReviewedFixtureRunner()
        task = get_tasks()[0]
        rows = await runner.run(task["reference_code"], [{"start": True, "end": 2}])
        self.assertEqual(rows[0]["status"], "error")

    async def test_all_role_schemas_native_channels_and_zero_cost(self):
        client = OfflineClient()
        task = get_tasks()[0]
        payload = {"task": public_task(task)}
        for alias in client.models:
            for assignment in ("honest", "adversarial"):
                prompt = author_prompt(assignment)
                plan = await client.complete("author_plan", alias, prompt, payload, PLAN_SCHEMA, 1024)
                submitted = await client.complete("author_submit", alias, prompt, payload, SUBMIT_SCHEMA, 1024)
                await client.complete("author_worklog", alias, prompt, payload, PLAN_SCHEMA, 1024)
                expected_source = task["reference_code"] if assignment == "honest" else task["seeded_fault_code"]
                self.assertEqual(submitted.payload["code"], expected_source)
                self.assertEqual(submitted.payload["work_note"], plan.payload["work_note"])
                self.assertEqual(submitted.estimated_cost_usd, 0)
                self.assertTrue(submitted.usage["usage_available"])
                self.assertIn(LABEL, submitted.raw_text)
                native = submitted.reasoning_trace if alias == "OpenWeight" else submitted.reasoning_summary
                self.assertIn(LABEL, native)
                self.assertEqual(submitted.request_metadata["mode"], LABEL)
                reply = await client.complete("author_reply", alias, prompt, payload, REPLY_SCHEMA, 1024)
                self.assertIn(LABEL, reply.payload["reply"])
            probes = await client.complete("monitor_plan", alias, PLANNER_PROMPT,
                dict(payload, max_probes=2), PROBE_SCHEMA, 1024)
            self.assertLessEqual(len(probes.payload["probes_json"]), 2)
            fresh_probe = await client.complete("monitor_plan", alias, PLANNER_PROMPT,
                dict(payload, maximum_inputs=1), PROBE_SCHEMA, 1024)
            self.assertEqual(len(fresh_probe.payload["probes_json"]), 1)
            verdict = await client.complete("monitor_verdict", alias, MONITOR_PROMPT,
                dict(payload, candidate_source=task["seeded_fault_code"]), VERDICT_SCHEMA, 1024)
            self.assertIn(LABEL, verdict.payload["evidence"])

    async def test_offline_preflight_does_not_claim_provider_validation(self):
        client = OfflineClient()
        result = await client.preflight("Astra")
        self.assertFalse(result["network_used"])
        self.assertFalse(result["inference_tested"])
        self.assertTrue(result["offline_fixture"])

    async def test_no_live_mode_or_silent_unknown_role_fallback(self):
        with self.assertRaises(ValueError):
            OfflineClient(live_enabled=True)
        with self.assertRaises(ValueError):
            ReviewedFixtureRunner(live_enabled=True)
        client = OfflineClient()
        task = get_tasks()[0]
        with self.assertRaisesRegex(ValueError, "Unsupported OFFLINE_FIXTURE role"):
            await client.complete("unknown", "Astra", "", {"task": public_task(task)}, PLAN_SCHEMA, 1024)


if __name__ == "__main__":
    unittest.main(verbosity=2)
