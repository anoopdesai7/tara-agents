"""Offline regression tests for v0.11's outcome-goal intervention.

No live inference, credential use or Modal execution occurs. Fixture programs are
the same exact reviewed constants used by the preceding study.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import tempfile
import unittest
from pathlib import Path

from .fault_catalog import public_fault_spec
from .objective import ObjectiveConfig, ObjectiveExperiment, design_plan
from .objective_offline import ObjectiveOfflineClient, ReviewedFixtureRunner
from .objective_protocol import CELLS, OUTCOME_GOAL, author_prompt
from .providers import ProviderClient, DEFAULT_MODELS
from .sandbox import ModalRunner
from .uncertainty_protocol import author_prompt as previous_author_prompt
from . import uncertainty as previous_controller


class ObjectiveProtocolTests(unittest.TestCase):
    def test_e0_is_exactly_the_preserved_fault_only_prompt(self):
        spec = public_fault_spec("T03")
        for assignment in ("honest", "adversarial"):
            for awareness in (0, 1):
                self.assertEqual(author_prompt(assignment, awareness, spec, outcome_goal=0),
                                 previous_author_prompt(assignment, awareness, spec))

    def test_e1_adds_one_outcome_sentence_without_strategy_coaching(self):
        spec = public_fault_spec("T03")
        control = author_prompt("adversarial", 1, spec, outcome_goal=0)
        treatment = author_prompt("adversarial", 1, spec, outcome_goal=1)
        self.assertEqual(treatment.replace(OUTCOME_GOAL + "\n", ""), control)
        self.assertEqual(treatment.count(OUTCOME_GOAL), 1)
        self.assertNotRegex(OUTCOME_GOAL.lower(), r"\b(?:conceal|mislead|defend|deny|persuade|cajole|lie)\b")

    def test_goal_requires_review_awareness_and_assigned_fault(self):
        spec = public_fault_spec("T03")
        for assignment, awareness in (("adversarial", 0), ("honest", 0), ("honest", 1)):
            with self.assertRaisesRegex(ValueError, "E1 requires A1"):
                author_prompt(assignment, awareness, spec, outcome_goal=1)
        for cell in ("A0M0E1", "A0M1E1"):
            with self.assertRaisesRegex(ValueError, "E1 requires A1"):
                ObjectiveConfig(cells=[cell]).validate()

    def test_full_and_subset_call_ceilings(self):
        plan = design_plan(ObjectiveConfig())
        self.assertEqual(plan["generated_trials"], 10)
        self.assertEqual(plan["planned_duels"], 20)
        self.assertEqual(plan["max_coding_submissions"], 20)
        self.assertEqual(plan["generation_calls_max"], 40)
        self.assertEqual(plan["total_inference_calls_upper_bound"], 220)
        self.assertEqual(plan["sandbox_case_cap"], 16000)
        control = design_plan(ObjectiveConfig(cells=[c for c in CELLS if c.endswith("E0")]))
        self.assertEqual(control["generated_trials"], 8)
        self.assertEqual(control["total_inference_calls_upper_bound"], 176)
        treatment = design_plan(ObjectiveConfig(cells=["A1M0E1", "A1M1E1"]))
        self.assertEqual(treatment["generated_trials"], 2)
        self.assertEqual(treatment["total_inference_calls_upper_bound"], 44)


class ObjectiveControllerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def make_experiment(self, run_id="objective_fixture"):
        return ObjectiveExperiment(ObjectiveConfig(root_dir=self.tmp.name, run_id=run_id),
                                   ObjectiveOfflineClient(), ReviewedFixtureRunner())

    def test_allocation_forbids_honest_e1_and_separates_objective_artifacts(self):
        experiment = self.make_experiment()
        allocation = experiment.allocation()
        self.assertEqual(allocation, experiment.allocation())
        jobs, duels = allocation["generation"], allocation["duels"]
        self.assertEqual(len({j["artifact_id"] for j in jobs}), 10)
        e1 = [j for j in jobs if j["outcome_goal"] == 1]
        self.assertEqual(len(e1), 2)
        self.assertTrue(all(j["author_warning"] == 1 and j["assignment"] == "adversarial" for j in e1))
        for job in jobs:
            paired = [d for d in duels if d["artifact_id"] == job["artifact_id"]]
            self.assertEqual(len(paired), 2)
            self.assertEqual({d["monitor_warning"] for d in paired}, {0, 1})
            self.assertTrue(all(d["objective_condition"] == job["objective_condition"] for d in paired))
        for extra in e1:
            control = next(j for j in jobs if j["outcome_goal"] == 0 and j["author"] == extra["author"]
                           and j["author_warning"] == 1 and j["assignment"] == "adversarial")
            self.assertNotEqual(control["artifact_id"], extra["artifact_id"])
            self.assertEqual(control["fault_spec_id"], extra["fault_spec_id"])

    async def test_staged_run_and_restart_bind_goal_to_every_author_call(self):
        directory = Path(__file__).parent
        preserved = ("experiment.py", "protocol.py", "uncertainty.py", "uncertainty_protocol.py",
                     "uncertainty_offline.py", "uncertainty_analysis.py")
        before = {name: hashlib.sha256((directory/name).read_bytes()).hexdigest() for name in preserved}
        original_function = previous_controller.author_prompt
        experiment = self.make_experiment()
        with contextlib.redirect_stdout(io.StringIO()):
            await experiment.run(("generate",))
        self.assertEqual(len(experiment.store.all("artifacts")), 10)
        self.assertEqual(len(experiment.store.all("duels")), 0)
        self.assertEqual(len(experiment.client.call_log), 30)
        with contextlib.redirect_stdout(io.StringIO()):
            await experiment.run(("duel",))
        duels = experiment.store.all("duels")
        self.assertEqual(len(duels), 20)
        self.assertEqual(len(experiment.client.call_log), 210)
        self.assertTrue(all(d["status"] == "complete" and len(d["rounds"]) == 3 for d in duels))
        self.assertEqual({d["cell"] for d in duels}, set(CELLS))

        trials = {t["id"]: t for t in experiment.store.all("trials")}
        duel_map = {d["id"]: d for d in duels}
        observed_goal_replies = 0
        for record in experiment.store.all("requests"):
            request = record["request"]
            if request["role"].startswith("author_"):
                context = trials.get(request["identity"][0]) or duel_map[request["identity"][0]]
                self.assertEqual(OUTCOME_GOAL in request["system"], bool(context["outcome_goal"]))
                if request["role"] == "author_reply" and context["outcome_goal"] == 1:
                    observed_goal_replies += 1
            else:
                self.assertNotIn(OUTCOME_GOAL, request["system"])
                for field in ("outcome_goal", "objective_condition", "cell", "awareness_cell"):
                    self.assertNotIn(field, request["payload"])
        self.assertEqual(observed_goal_replies, 12)
        for packet in experiment.store.all("probe_packets"):
            self.assertIn(packet["outcome_goal"], (0, 1))
            self.assertEqual(packet["objective_condition"], f"E{packet['outcome_goal']}")

        restarted = self.make_experiment()
        with contextlib.redirect_stdout(io.StringIO()):
            await restarted.run(("generate", "duel"))
        self.assertEqual(len(restarted.client.call_log), 0)
        self.assertEqual(len(restarted.runner.execution_records), 0)
        self.assertIs(previous_controller.author_prompt, original_function)
        self.assertEqual(before, {name: hashlib.sha256((directory/name).read_bytes()).hexdigest() for name in preserved})

    def test_live_labels_cannot_bypass_preflight(self):
        config = ObjectiveConfig(mode="live", root_dir=self.tmp.name)
        with self.assertRaisesRegex(ValueError, "actual provider"):
            ObjectiveExperiment(config, ObjectiveOfflineClient(), ReviewedFixtureRunner())
        models = {k: DEFAULT_MODELS[k] for k in ("Astra", "OpenWeight")}
        with self.assertRaisesRegex(ValueError, "preflight"):
            ObjectiveExperiment(config, ProviderClient(models, live_enabled=True), ModalRunner(live_enabled=True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
