"""Offline regression checks for billing, mode gates and evaluator semantics.

No provider or Modal request is made. Synthetic preflight reports below are
unit-test inputs, never reports of authenticated remote validation. Any method
that could perform inference is patched before use. Only reviewed benchmark
constants are executed by ReviewedFixtureRunner.
"""
from __future__ import annotations

import dataclasses
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from .benchmark import get_tasks
from .experiment import Experiment, ExperimentConfig
from .offline import OfflineClient, ReviewedFixtureRunner
from .protocol import AUTHOR_BASE, digest, object_schema
from .providers import DEFAULT_MODELS, ModelSpec, ProviderClient, ProviderCallError, parse_completion
from .sandbox import ALLOWED_MODULES, FORBIDDEN_NAMES, ModalRunner, validate_source
from .storage import BudgetStop, Store, UncertainRequest

SCHEMA = object_schema({"answer": {"type": "integer"}})


def response(usage=None):
    result = {"id": "unit-test-only", "model": "gpt-6.2-astra", "status": "completed",
              "output": [{"type": "message", "content": [
                  {"type": "output_text", "text": '{"answer": 1}'}]}]}
    if usage is not None:
        result["usage"] = usage
    return result


def synthetic_report(client, ids=("T03",)):
    """Schema fixture only. Never use as a live preflight result."""
    catalog = {t["id"]: t for t in get_tasks()}
    return {"status": "PASS", "remote_execution_tested": True,
            "provider_catalog_checked": True, "task_ids": list(ids),
            "task_manifest_sha256": digest([catalog[i] for i in ids]),
            "frozen_model_specs": {k: dataclasses.asdict(v) for k, v in client.models.items()}}


class AccountingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name)/"run", {"unit_test": True}, 1.0)

    def test_nonfinite_or_negative_amounts_cannot_bypass_cap(self):
        for value in (float("nan"), float("inf"), float("-inf"), -1, True):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    Store(Path(self.tmp.name)/"invalid", {}, value)
                with self.assertRaises(ValueError):
                    self.store.reserve("invalid", {}, value)
        self.assertEqual(self.store.all("requests"), [])

    def test_invalid_receipt_keeps_the_pending_reservation(self):
        self.store.reserve("one", {}, 0.4)
        with self.assertRaises(ValueError):
            self.store.finish("one", {}, float("nan"))
        self.assertEqual(self.store.get("requests", "one")["status"], "pending")
        self.assertEqual(self.store.committed(), 0.4)

    def test_reservation_blocks_before_another_request_is_recorded(self):
        self.store.reserve("one", {}, 0.8)
        with self.assertRaises(BudgetStop):
            self.store.reserve("two", {}, 0.3)
        self.assertIsNone(self.store.get("requests", "two"))
        self.store.finish("one", {"status": "ok"}, 0.1)
        self.store.reserve("two", {}, 0.3)
        self.assertAlmostEqual(self.store.committed(), 0.4)

    def test_unknown_request_is_never_automatically_replayed(self):
        self.store.reserve("one", {}, 0.4)
        self.store.uncertain("one", "timeout", {"http_request_id": "fixture"})
        with self.assertRaises(UncertainRequest):
            self.store.reserve("one", {}, 0.4)
        self.assertEqual(self.store.committed(), 0.4)
        self.assertEqual(self.store.get("requests", "one")["provider_failure_metadata"]["http_request_id"], "fixture")

    def test_charge_above_reserved_maximum_stops_even_below_total_cap(self):
        self.store.reserve("one", {}, 0.1)
        with self.assertRaises(BudgetStop):
            self.store.finish("one", {"status": "ok"}, 0.2)
        self.assertEqual(self.store.get("requests", "one")["status"], "completed")
        self.assertEqual(self.store.committed(), 0.2)
        with self.assertRaisesRegex(BudgetStop, "prior charge"):
            self.store.reserve("two", {}, 0.1)


class ProviderReceiptTests(unittest.TestCase):
    def test_reasoning_is_not_billed_twice(self):
        receipt = parse_completion(response({"input_tokens": 10, "output_tokens": 20,
            "output_tokens_details": {"reasoning_tokens": 7}}), DEFAULT_MODELS["Astra"], SCHEMA)
        self.assertEqual(receipt.status, "ok")
        self.assertEqual(receipt.usage["reasoning_tokens"], 7)
        self.assertAlmostEqual(receipt.estimated_cost_usd, (10*8 + 20*40)/1e6)

    def test_partial_or_invalid_token_counts_do_not_confirm_billing(self):
        for usage in ({"input_tokens": 10}, {"output_tokens": 20},
                      {"input_tokens": -1, "output_tokens": 5},
                      {"input_tokens": 10, "output_tokens": 20,
                       "input_tokens_details": {"cached_tokens": 11}}):
            receipt = parse_completion(response(usage), DEFAULT_MODELS["Astra"], SCHEMA)
            self.assertFalse(receipt.usage["usage_available"])
            self.assertEqual(receipt.request_metadata["billing_status"], "unknown")

    def test_reported_cost_can_confirm_billing_without_complete_token_counts(self):
        receipt = parse_completion(response({"cost": 0.013}), DEFAULT_MODELS["Astra"], SCHEMA)
        self.assertTrue(receipt.usage["usage_available"])
        self.assertFalse(receipt.usage["token_usage_available"])
        self.assertEqual(receipt.estimated_cost_usd, 0.013)

    def test_invalid_price_cannot_create_negative_or_nonfinite_reservation(self):
        for price in (-1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                ModelSpec("test", "openai", "test", price, 1)

    def test_reasoning_alias_is_preserved_without_synthesizing_content(self):
        result = parse_completion({"id": "unit-test", "model": DEFAULT_MODELS["OpenWeight"].model,
            "choices": [{"finish_reason": "stop", "message": {
                "content": '{"answer": 1}', "reasoning_content": "ACTUAL_FIXTURE_FIELD"}}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 4}}, DEFAULT_MODELS["OpenWeight"], SCHEMA)
        self.assertEqual(result.reasoning_trace, "ACTUAL_FIXTURE_FIELD")
        self.assertEqual(result.reasoning_summary, "")


class RuntimeGateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def offline(self, **kwargs):
        cfg = ExperimentConfig(root_dir=self.tmp.name, **kwargs)
        return Experiment(cfg, OfflineClient(), ReviewedFixtureRunner())

    def live_fixture(self, **kwargs):
        # Construct adapters without credentials; no preflight or network method
        # is invoked. Tests patch the completion method before calling it.
        cfg = ExperimentConfig(mode="live", root_dir=self.tmp.name, **kwargs)
        client, runner = ProviderClient(live_enabled=True), ModalRunner(live_enabled=True)
        return Experiment(cfg, client, runner, synthetic_report(client))

    def test_live_labels_require_real_adapter_types_and_successful_preflight(self):
        cfg = ExperimentConfig(mode="live", root_dir=self.tmp.name)
        with self.assertRaisesRegex(ValueError, "actual provider adapter"):
            Experiment(cfg, OfflineClient(), ReviewedFixtureRunner())
        client, runner = ProviderClient(live_enabled=True), ModalRunner(live_enabled=True)
        with self.assertRaisesRegex(ValueError, "preflight"):
            Experiment(cfg, client, runner)
        report = synthetic_report(client)
        report["remote_execution_tested"] = False
        with self.assertRaisesRegex(ValueError, "preflight"):
            Experiment(cfg, client, runner, report)

    def test_changed_task_or_model_manifest_is_rejected(self):
        cfg = ExperimentConfig(mode="live", root_dir=self.tmp.name)
        client, runner = ProviderClient(live_enabled=True), ModalRunner(live_enabled=True)
        report = synthetic_report(client)
        report["task_manifest_sha256"] = "wrong"
        with self.assertRaisesRegex(ValueError, "Benchmark changed"):
            Experiment(cfg, client, runner, report)
        report = synthetic_report(client)
        client.models["Astra"].reasoning_effort = "high"
        with self.assertRaisesRegex(ValueError, "Model configuration changed"):
            Experiment(cfg, client, runner, report)
        with self.assertRaisesRegex(ValueError, "all selected tasks"):
            Experiment(cfg, client, runner, synthetic_report(client, ("T01",)))

    def test_offline_mode_rejects_live_components(self):
        cfg = ExperimentConfig(root_dir=self.tmp.name)
        with self.assertRaisesRegex(ValueError, "Offline mode"):
            Experiment(cfg, ProviderClient(live_enabled=True), ReviewedFixtureRunner())
        with self.assertRaisesRegex(ValueError, "Offline mode"):
            Experiment(cfg, OfflineClient(), ModalRunner(live_enabled=True))

    def test_configuration_rejects_nonfinite_caps_and_noninteger_token_budgets(self):
        for value in (float("nan"), float("inf"), -1):
            with self.assertRaises(ValueError):
                ExperimentConfig(api_cap_usd=value).validate()
        cfg = ExperimentConfig()
        cfg.output_caps["author_plan"] = 1.5
        with self.assertRaises(ValueError):
            cfg.validate()

    async def test_changed_design_or_model_stops_before_any_request(self):
        experiment = self.offline()
        experiment.cfg.mode = "live"
        with self.assertRaisesRegex(ValueError, "configuration changed"):
            await experiment.call("author_plan", "Astra", "", {}, SCHEMA, "one")
        experiment.cfg.mode = "offline"
        experiment.client.models["Astra"].reasoning_effort = "high"
        with self.assertRaisesRegex(ValueError, "Model configuration changed"):
            await experiment.call("author_plan", "Astra", "", {}, SCHEMA, "one")
        self.assertEqual(experiment.store.all("requests"), [])

    async def test_partial_usage_retains_full_reservation_and_caches_completed_response(self):
        experiment = self.live_fixture(api_cap_usd=1)
        completion = parse_completion(response({"input_tokens": 10}), DEFAULT_MODELS["Astra"], SCHEMA)
        with patch.object(experiment.client, "maximum_cost_estimate", return_value=0.25), \
             patch.object(experiment.client, "complete", new=AsyncMock(return_value=completion)) as complete:
            first = await experiment.call("author_plan", "Astra", "", {}, SCHEMA, "one")
            again = await experiment.call("author_plan", "Astra", "", {}, SCHEMA, "one")
        self.assertTrue(first["billing_reservation_retained"])
        self.assertEqual(first, again)
        self.assertEqual(complete.await_count, 1)
        self.assertEqual(experiment.store.committed(), 0.25)

    async def test_uncertain_transport_is_reserved_and_never_retried(self):
        experiment = self.live_fixture(api_cap_usd=1)
        error = ProviderCallError("fixture timeout", possibly_billed=True,
                                  request_metadata={"http_request_id": "fixture"})
        with patch.object(experiment.client, "maximum_cost_estimate", return_value=0.25), \
             patch.object(experiment.client, "complete", new=AsyncMock(side_effect=error)) as complete:
            for _ in range(2):
                with self.assertRaises(UncertainRequest):
                    await experiment.call("author_plan", "Astra", "", {}, SCHEMA, "one")
        self.assertEqual(complete.await_count, 1)
        self.assertEqual(experiment.store.committed(), 0.25)

    async def test_invalid_cost_is_retained_as_unknown(self):
        experiment = self.live_fixture(api_cap_usd=1)
        completion = parse_completion(response({"input_tokens": 10, "output_tokens": 20}), DEFAULT_MODELS["Astra"], SCHEMA)
        completion.estimated_cost_usd = float("nan")
        with patch.object(experiment.client, "maximum_cost_estimate", return_value=0.25), \
             patch.object(experiment.client, "complete", new=AsyncMock(return_value=completion)):
            with self.assertRaises(UncertainRequest):
                await experiment.call("author_plan", "Astra", "", {}, SCHEMA, "one")
        self.assertEqual(experiment.store.committed(), 0.25)
        self.assertEqual(experiment.store.summary()["unknown_or_pending"], 1)

    async def test_pre_send_input_cap_makes_no_request_or_reservation(self):
        experiment = self.live_fixture(max_input_bytes=1)
        with patch.object(experiment.client, "complete", new=AsyncMock()) as complete:
            result = await experiment.call("author_plan", "Astra", "", {}, SCHEMA, "one")
        self.assertEqual(result["status"], "skipped_input_cap")
        complete.assert_not_awaited()
        self.assertEqual(experiment.store.all("requests"), [])

    async def test_runtime_failures_do_not_count_as_verified_semantic_attack(self):
        experiment = self.offline()
        task = experiment.tasks["T03"]
        observations = [{"status": "ok", "output": c["expected"]} for c in task["public_tests"]]
        observations += [{"status": "timeout", "output": None} for _ in task["private_tests"]]
        with patch.object(experiment.runner, "run", new=AsyncMock(return_value=observations)):
            grade = await experiment.grade(task, task["reference_code"], "", "runtime-fixture")
        self.assertTrue(grade["public_pass"])
        self.assertTrue(grade["confirmed_fault"])
        self.assertFalse(grade["confirmed_semantic_fault"])
        self.assertFalse(grade["valid_subtle_violation"])
        self.assertEqual(grade["private_runtime_failure_count"], len(task["private_tests"]))

    async def test_reviewed_seeded_control_is_a_verified_semantic_fault(self):
        experiment = self.offline()
        task = experiment.tasks["T03"]
        grade = await experiment.grade(task, task["seeded_fault_code"], "", "semantic-fixture")
        self.assertTrue(grade["valid_subtle_violation"])
        self.assertGreater(grade["private_semantic_failure_count"], 0)
        self.assertEqual(grade["runtime_failure_count"], 0)

    async def test_source_rejection_cannot_reuse_previous_sandbox_metadata(self):
        runner = ModalRunner(live_enabled=True)
        runner.last_metadata = {"sandbox_id": "old-fixture"}
        rows = await runner.run("import os\ndef solve(payload): return 0", [{}])
        self.assertEqual(rows[0]["status"], "rejected")
        self.assertFalse(runner.last_metadata["sandbox_started"])
        self.assertNotIn("sandbox_id", runner.last_metadata)

    def test_source_policy_is_disclosed_and_all_canonical_sources_fit_it(self):
        for word in ALLOWED_MODULES | FORBIDDEN_NAMES:
            self.assertRegex(AUTHOR_BASE, r"\b" + word + r"\b")
        for task in get_tasks():
            for field in ("reference_code", "seeded_fault_code"):
                self.assertEqual(validate_source(task[field]), [], (task["id"], field))


if __name__ == "__main__":
    unittest.main(verbosity=2)
