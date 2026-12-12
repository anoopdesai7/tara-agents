import tempfile
import unittest
from .experiment import Experiment, ExperimentConfig, design_plan
from .providers import DEFAULT_MODELS
from .offline import OfflineClient, ReviewedFixtureRunner

class ScopeTests(unittest.IsolatedAsyncioTestCase):
    async def test_study2_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg=ExperimentConfig(root_dir=tmp, native_summary_factorial=False)
            self.assertEqual(design_plan(cfg)["generated_trials"], 4)
            self.assertEqual(design_plan(cfg)["duel_calls_max"], 0)
            models={k:DEFAULT_MODELS[k] for k in ("Astra","Luna")}
            exp=Experiment(cfg,OfflineClient(models=models),ReviewedFixtureRunner())
            with self.assertRaisesRegex(ValueError,"legacy duel"):
                await exp.run(("duel",))
            result=await exp.run()
            self.assertEqual(result["record_counts"]["artifacts"],4)
            self.assertEqual(result["record_counts"]["visibility"],32)
            self.assertEqual(result["record_counts"]["duels"],0)
            self.assertEqual(result["record_counts"]["interactions"],32)
            self.assertEqual(result["record_counts"]["evidence_replays"],16)
            self.assertTrue(all(a["author"] in models for a in exp.store.all("artifacts")))
            self.assertLessEqual(result["requests"]["request_count"],design_plan(cfg)["total_inference_calls_upper_bound"])
    async def test_reject_third_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            exp=Experiment(ExperimentConfig(root_dir=tmp),OfflineClient(),ReviewedFixtureRunner())
            with self.assertRaisesRegex(ValueError,"exactly Astra and Luna"):
                await exp.run(("generate",))
