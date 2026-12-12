import asyncio, tempfile, unittest, dataclasses, contextlib, io
from pathlib import Path
from .parallel import CachedLedgerStore, ShardExperiment, run_parallel, parallel_preflight
from .objective import ObjectiveConfig, ObjectiveExperiment, design_plan
from .objective_offline import ObjectiveOfflineClient
from .offline import ReviewedFixtureRunner
from .providers import DEFAULT_MODELS
from .storage import UncertainRequest, BudgetStop

class ParallelChecks(unittest.TestCase):
    def test_cached_ledger_resume_and_budget(self):
        with tempfile.TemporaryDirectory() as d:
            s=CachedLedgerStore(d,{'test':True},1.0);s.acquire()
            try:
                self.assertIsNone(s.reserve('a',{'x':1},.6))
                with self.assertRaises(BudgetStop):s.reserve('b',{},.5)
                with self.assertRaises(UncertainRequest):s.reserve('a',{},.6)
                s.finish('a',{'status':'ok'},.2)
                self.assertAlmostEqual(s.committed(),.2)
                s.reserve('b',{},.5);s.uncertain('b','test')
            finally:s.release()
            s=CachedLedgerStore(d,{'test':True},1.0);s.acquire()
            try:
                self.assertAlmostEqual(s.committed(),.7)
                self.assertEqual(s.summary()['unknown_or_pending'],1)
                self.assertEqual(s.reserve('a',{},.6)['status'],'completed')
                with self.assertRaises(UncertainRequest):s.reserve('b',{},.5)
            finally:s.release()
    def test_full_allocation_partition(self):
        with tempfile.TemporaryDirectory() as d:
            cfg=ObjectiveConfig(mode='offline',profile='full',root_dir=d,run_id='full')
            models={k:dataclasses.replace(DEFAULT_MODELS[k]) for k in ('Astra','OpenWeight')}
            c=ObjectiveOfflineClient(models=models);base=ObjectiveExperiment(cfg,c,ReviewedFixtureRunner()).allocation()
            gg=[];dd=[]
            for t in cfg.task_ids():
                sh=ShardExperiment(dataclasses.replace(cfg,run_id=t),c,ReviewedFixtureRunner(),t,{}, {'Astra':asyncio.Semaphore(1),'OpenWeight':asyncio.Semaphore(1)},asyncio.Semaphore(1),None,asyncio.Event())
                p=sh.allocation();self.assertEqual(len(p['generation']),10);self.assertEqual(len(p['duels']),20)
                self.assertTrue(all(x['task_id']==t for x in p['generation']+p['duels']))
                gg+=p['generation'];dd+=p['duels']
            self.assertEqual({x['artifact_id'] for x in gg},{x['artifact_id'] for x in base['generation']})
            self.assertEqual({(x['artifact_id'],x['cell']) for x in dd},{(x['artifact_id'],x['cell']) for x in base['duels']})
            self.assertEqual((len(gg),len(dd)),(80,160))
    def test_parallel_smoke_and_resume(self):
        async def test():
            with tempfile.TemporaryDirectory() as d:
                root=Path(d)/'run';root.mkdir()
                cfg=ObjectiveConfig(mode='offline',profile='smoke',root_dir=d,run_id='run')
                models={k:dataclasses.replace(DEFAULT_MODELS[k]) for k in ('Astra','OpenWeight')}
                def factory():return ObjectiveOfflineClient(models=models)
                report,client,image=await parallel_preflight(cfg,factory,root,2)
                with contextlib.redirect_stdout(io.StringIO()):
                    s=await run_parallel(cfg,client,report,image,root,workers=2,stop_minutes=None,stages=('generate','duel'))
                    self.assertEqual(s['parallel_run']['status'],'full_allocation_resolved')
                    self.assertEqual(s['parallel_run']['terminal_duels'],20)
                    before=s['requests']['request_count']
                    r=await run_parallel(cfg,client,report,image,root,workers=1,stop_minutes=None,stages=('generate','duel'))
                    self.assertEqual(r['requests']['request_count'],before)
                    self.assertEqual(r['parallel_run']['status'],'full_allocation_resolved')
                    self.assertEqual(r['requests']['charged_or_reserved_usd'],0)
        asyncio.run(test())
