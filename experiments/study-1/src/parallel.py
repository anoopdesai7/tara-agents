"""Task-isolated orchestration for the unchanged Study 1 objective protocol.
No participant prompts, scoring, sandbox supervisor, or model routes are changed.
Only independent tasks are scheduled concurrently; each task is sequential.
"""
from __future__ import annotations
import asyncio, copy, dataclasses, hashlib, json, math, shutil, time
from collections import Counter
from pathlib import Path
from .benchmark import get_tasks
from .objective import ObjectiveConfig, ObjectiveExperiment, design_plan
from .objective_analysis import analyze, export_transcripts
from .protocol import digest
from .storage import Store, atomic_json, BudgetStop, UncertainRequest, money
from .sandbox import ModalRunner, _SUPERVISOR
from .objective_offline import ObjectiveOfflineClient
from .offline import ReviewedFixtureRunner
from .providers import ProviderClient, ModelSpec
from .runtime_preflight import preflight
from .uncertainty_protocol import VERSION as AWARENESS_VERSION

GROUPS = ('trials','artifacts','duels','requests','quarantines','probe_packets','executions')
TERMINAL = {'complete','incomplete','quarantined_disclosure','artifact_unavailable'}

class CachedLedgerStore(Store):
    """Cache shard record groups only while the exclusive lock is held.
    Every update is durably written before updating the cache. No in-memory-only receipts.
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._cache = None
    def acquire(self):
        super().acquire()
        try:
            self._cache = {g:{p.stem:json.loads(p.read_text()) for p in sorted((self.root/g).glob('*.json'))}
                           for g in GROUPS}
        except BaseException:
            self.release()
            raise
    def release(self):
        self._cache = None
        super().release()
    def get(self, group, key):
        if self._cache is not None and group in self._cache:
            return copy.deepcopy(self._cache[group].get(key))
        return super().get(group,key)
    def all(self, group):
        if self._cache is not None and group in self._cache:
            return [copy.deepcopy(self._cache[group][k]) for k in sorted(self._cache[group])]
        return super().all(group)
    def put(self, group, key, value):
        super().put(group,key,value)
        if self._cache is not None and group in self._cache:
            self._cache[group][key] = copy.deepcopy(value)
    def summary(self):
        if self._cache is not None:
            req=self._cache['requests'].values()
            return {'api_cap_usd':self.cap,'charged_or_reserved_usd':self.committed(),
                    'request_count':len(req),'completed_requests':sum(r['status']=='completed' for r in req),
                    'unknown_or_pending':sum(r['status'] in ('unknown','pending') for r in req)}
        return super().summary()
    def committed(self):
        if self._cache is not None:
            return money(sum(money(r.get('charged_or_reserved_usd',0)) for r in self._cache['requests'].values()))
        return super().committed()
    def reserve(self, key, request, maximum):
        if self._cache is None:
            return super().reserve(key,request,maximum)
        maximum=money(maximum,'Request reservation')
        old=self.get('requests',key)
        if old:
            if old['status'] in ('pending','unknown'):
                raise UncertainRequest('Possibly billed request lacks a confirmed receipt; automatic replay is disabled.')
            return old
        if any(r.get('price_reservation_exceeded',False) for r in self._cache['requests'].values()):
            raise BudgetStop('A prior charge exceeded its reservation; inspect provider prices before continuing.')
        if self.committed()+maximum>self.cap+1e-9:
            raise BudgetStop(f'Shard API spending stop: committed/reserved ${self.committed():.2f}, next ${maximum:.2f}, cap ${self.cap:.2f}')
        self.put('requests',key,{'status':'pending','request':request,'reserved_usd':maximum,
                                'charged_or_reserved_usd':maximum,'started_at':time.time()})
        return None

class SandboxServiceUncertain(RuntimeError):
    pass

class ShardExperiment(ObjectiveExperiment):
    def __init__(self, config, client, runner, task_id, report, model_gates, sandbox_gate, deadline, parent_stop):
        super().__init__(config,client,runner,preflight_report=report)
        if task_id not in self.cfg.task_ids(): raise ValueError('Task outside profile')
        self.task_id=task_id
        self.model_gates=model_gates
        self.sandbox_gate=sandbox_gate
        self.deadline=deadline
        self.parent_stop=parent_stop
        self.store=CachedLedgerStore(self.store.root,self.manifest,self.cfg.api_cap_usd)
        self.progress={'generation_resolved':0,'duels_resolved':0,'duels_complete':0,'model_requests':0,'usd':0.0,'state':'queued'}
    def allocation(self):
        # Filter the original full-profile randomized allocation; no treatment change.
        original=super().allocation()
        return {**original,'generation':[x for x in original['generation'] if x['task_id']==self.task_id],
                'duels':[x for x in original['duels'] if x['task_id']==self.task_id],
                'shard_task_id':self.task_id,'order_note':original['order_note']+' Filtered to one task; task shards run concurrently.'}
    def gate(self):
        if self.parent_stop.is_set(): raise BudgetStop('Parent stop: inspect another shard for provider rate-limit or price-reservation breach.')
        if self.deadline is not None and time.monotonic()>=self.deadline:
            raise BudgetStop('Soft wall-clock stop: no new external work; safe to resume cached records.')
    async def call(self, role, alias, system, payload, schema, identity):
        self.gate()
        async with self.model_gates[alias]:
            self.gate()
            try:
                before=self.store.summary()['request_count']
                out=await super().call(role,alias,system,payload,schema,identity)
                if (out.get('request_metadata') or {}).get('http_status')==429 and self.store.summary()['request_count']>before:
                    self.parent_stop.set()
                    print(f'[{self.task_id}] Provider HTTP 429; new dispatches paused across all shards. Receipt retained.',flush=True)
                return out
            except BudgetStop:
                if any(x.get('price_reservation_exceeded') for x in self.store.all('requests')):
                    self.parent_stop.set()
                raise
    async def execute(self, code, inputs, identity):
        self.gate()
        async with self.sandbox_gate:
            self.gate()
            try:
                return await super().execute(code,inputs,identity)
            except Exception as exc:
                # Only the specific observed Modal transport failure is terminalized.
                # A cached uncertain execution, unrelated error or cancellation is NOT retried.
                if (isinstance(self.runner,ModalRunner) and type(exc).__name__=='ServiceError'
                        and type(exc).__module__.startswith('modal')):
                    key=digest({'code':code,'inputs':inputs,'identity':identity})
                    rec=self.store.get('executions',key)
                    if rec and rec.get('status')=='unknown' and rec.get('error')=='ServiceError':
                        raise SandboxServiceUncertain(f'Modal ServiceError; execution {key} unknown; no replay') from exc
                raise
    def update_progress(self,state=None):
        if self.store._cache is not None:
            g=self.store._cache['artifacts'].values();d=self.store._cache['duels'].values()
        else:
            g=self.store.all('artifacts');d=self.store.all('duels')
        b=self.store.summary()
        self.progress.update(generation_resolved=len(g),duels_resolved=sum(x.get('status') in TERMINAL for x in d),
                             duels_complete=sum(x.get('status')=='complete' for x in d),model_requests=b['request_count'],
                             usd=b['charged_or_reserved_usd'])
        if state is not None:self.progress['state']=state
    async def run(self, stages=('generate','duel')):
        if not stages or not set(stages)<={'generate','duel'}: raise ValueError('Invalid stages')
        self.store.acquire()
        failures=0
        alloc=self.allocation()
        try:
            self.store.put('allocation','plan',alloc)
            self.update_progress('running')
            for stage,jobs in [('generate',alloc['generation']),('duel',alloc['duels'])]:
                if stage not in stages:continue
                for job in jobs:
                    self.gate()
                    aid=job['artifact_id']
                    artifact=self.store.get('artifacts',aid)
                    if stage=='generate' and artifact is not None:continue
                    if stage=='duel':
                        if artifact is None:continue
                        key=digest([AWARENESS_VERSION,aid,job['cell'],job['monitor'],'duel'])
                        old=self.store.get('duels',key)
                        if old and old.get('status') in TERMINAL:continue
                    try:
                        if stage=='generate':await self.generate(job)
                        else:await self.duel(artifact,job)
                    except (UncertainRequest,SandboxServiceUncertain) as exc:
                        if isinstance(exc,SandboxServiceUncertain): reason='modal_service_error_uncertain'
                        elif self._is_http503(exc): reason='provider_http_503_uncertain'
                        else:raise
                        if stage=='generate':
                            self._finish_artifact(dict(job,id=aid,status='generation_failed',reason=reason,attempts=[]))
                        else:
                            record=self.store.get('duels',key)
                            if not record or record.get('status')!='in_progress':raise
                            record.update(status='incomplete',reason=reason,final=None)
                            self.store.put('duels',key,record)
                        failures+=1
                        print(f'[{self.task_id}] {reason}: affected episode unavailable, original receipts retained.',flush=True)
                        if failures>=3:raise BudgetStop('Three uncertain infrastructure episodes in this shard; paused for inspection.')
                    finally:
                        self.update_progress()
                    await asyncio.sleep(0)
            self.update_progress('selected_stages_complete')
            self.store.put('status','latest',{'status':'selected_stages_complete','stages':list(stages),'budget':self.store.summary(),
                                            'planned_trials':len(alloc['generation']),'planned_duels':len(alloc['duels']),'progress':self.progress})
        except (BudgetStop,UncertainRequest) as exc:
            self.update_progress('paused')
            self.store.put('status','latest',{'status':'paused','reason':str(exc),'budget':self.store.summary(),'progress':self.progress})
            print(f'[{self.task_id}] paused: {exc}',flush=True)
        except Exception as exc:
            self.update_progress('error')
            self.store.put('status','latest',{'status':'error','reason':type(exc).__name__+': '+str(exc),'budget':self.store.summary(),'progress':self.progress})
            print(f'[{self.task_id}] stopped: {type(exc).__name__}: {exc}',flush=True)
        finally:
            self.store.release()
        return dict(self.progress)


def make_runner(mode, image_id=None):
    return ModalRunner(live_enabled=True,pinned_image_id=image_id) if mode=='live' else ReviewedFixtureRunner()

async def parallel_preflight(cfg, client_factory, parent, modal_limit, prior_image=None):
    """Validate one canonical task to pin the image, then test other tasks concurrently.
    Every preflight has a separate runner + receipt. No paid model inference.
    """
    tids=cfg.task_ids(); root=Path(parent)/'preflight_history'/str(time.time_ns())
    async def one(tid,image):
        client=client_factory(); runner=make_runner(cfg.mode,image)
        result=await preflight(client,runner,task_ids=[tid],output_dir=root/tid)
        return result,client
    first,first_client=await one(tids[0],prior_image)
    images={r.get('image_id') for r in first['modal_sandbox_records'] if r.get('image_id')}
    if cfg.mode=='live' and (len(images)!=1 or (prior_image and images!={prior_image})):
        raise RuntimeError('First task failed exact image pinning')
    image=next(iter(images),None)
    gate=asyncio.Semaphore(modal_limit)
    async def bounded(tid):
        async with gate:return await one(tid,image)
    others=await asyncio.gather(*(bounded(tid) for tid in tids[1:]),return_exceptions=True)
    failures=[(tids[i+1],x) for i,x in enumerate(others) if isinstance(x,BaseException)]
    if failures:raise RuntimeError('Parallel preflight failed; no inference started: '+str([(t,type(x).__name__) for t,x in failures]))
    reports=[first]+[x[0] for x in others]
    specs=first['frozen_model_specs']
    supervisor=hashlib.sha256(_SUPERVISOR.encode()).hexdigest()
    recs=[r for x in reports for r in x['modal_sandbox_records']]
    if any(x['status']!='PASS' or x['model_inference_calls']!=0 or x['frozen_model_specs']!=specs for x in reports):
        raise RuntimeError('Preflight receipts disagree')
    if cfg.mode=='live' and (not all(x['remote_execution_tested'] and x['provider_catalog_checked'] for x in reports)
                             or {r.get('image_id') for r in recs}!={image}
                             or {r.get('supervisor_sha256') for r in recs}!={supervisor}):
        raise RuntimeError('Canonical runtime identity mismatch')
    catalog={t['id']:t for t in get_tasks()}
    combined={**first,'task_ids':tids,'task_manifest_sha256':digest([catalog[t] for t in tids]),
              'tasks':[r for x in reports for r in x['tasks']], 'modal_sandbox_records':recs,
              'observed_case_executions':sum(x['observed_case_executions'] for x in reports),
              'modal_batch_count':sum(x['modal_batch_count'] for x in reports),
              'modal_case_executions':sum(x['modal_case_executions'] for x in reports),
              'modal_requested_batches':sum(x['modal_requested_batches'] for x in reports),
              'modal_requested_cases':sum(x['modal_requested_cases'] for x in reports),
              'completed_at_unix':time.time(),'shard_preflight_receipts':str(root)}
    atomic_json(Path(parent)/'latest_runtime_preflight.json',combined)
    return combined,first_client,image


def combined_snapshot(parent, cfg, workers):
    """Build a separate aggregate record view; never mutate shard journals.
    Atomic file writes and duplicate/foreign-task checks. A partial snapshot remains explicitly partial.
    """
    parent=Path(parent); root=parent/'combined'; root.mkdir(exist_ok=True)
    manifest=copy.deepcopy(workers[0].manifest)
    manifest['config']['run_id']=cfg.run_id
    manifest['config']['sandbox_case_cap']=cfg.sandbox_case_cap
    manifest['parallel_shards']=[{'task_id':w.task_id,'directory':str(w.store.root.relative_to(parent))} for w in workers]
    atomic_json(root/'manifest.json',manifest)
    generation=[];duels=[];index={g:{} for g in GROUPS}
    for w in workers:
        plan=w.allocation();generation.extend(plan['generation']);duels.extend(plan['duels'])
        if w.store.lock.exists(): raise RuntimeError('Cannot merge active shard')
        for g in GROUPS:
            for p in sorted((w.store.root/g).glob('*.json')):
                if p.name in index[g]:raise ValueError('Duplicate record key across shards: '+g+'/'+p.name)
                data=json.loads(p.read_text())
                if data.get('task_id') is not None and data['task_id']!=w.task_id:
                    raise ValueError('Foreign task record in shard')
                index[g][p.name]=p
    if len({x['artifact_id'] for x in generation})!=len(generation) or len({(x['artifact_id'],x['cell']) for x in duels})!=len(duels):
        raise ValueError('Duplicate planned trial/duel')
    plan=design_plan(cfg)
    if len(generation)!=plan['generated_trials'] or len(duels)!=plan['planned_duels']:
        raise ValueError('Aggregate allocation does not cover the full profile')
    atomic_json(root/'allocation'/'plan.json',{'generation':generation,'duels':duels,'seed':cfg.seed,'parallel':True})
    for group,records in index.items():
        out=root/group;out.mkdir(exist_ok=True)
        unexpected={p.name for p in out.glob('*.json')}-set(records)
        if unexpected:raise RuntimeError('Unexpected stale merged records: '+group+'; inspect before proceeding')
        for name,p in records.items():
            dest=out/name
            if dest.exists() and dest.read_bytes()==p.read_bytes():continue
            tmp=dest.with_suffix('.json.tmp')
            shutil.copyfile(p,tmp)
            tmp.replace(dest)
    status={w.task_id:w.store.get('status','latest') for w in workers}
    expected={'artifacts':plan['generated_trials'],'duels':plan['planned_duels']}
    terminal_counts={g:len(index[g]) for g in GROUPS}
    resolved=sum(sum(x.get('status') in TERMINAL for x in w.store.all('duels')) for w in workers)
    complete=(len(index['artifacts'])==expected['artifacts'] and resolved==expected['duels'])
    receipt={'status':'full_allocation_resolved' if complete else 'partial_allocation',
             'expected':expected,'record_counts':terminal_counts,'terminal_duels':resolved,'shards':status,
             'note':'Resolved includes unavailable/incomplete; inspect scientific denominators. Missing unstarted trials are not counted as observed by the underlying analyzer.'}
    atomic_json(root/'status'/'latest.json',receipt)
    atomic_json(parent/'parallel_status.json',receipt)
    summary=analyze(root)
    summary['parallel_run']=receipt
    atomic_json(root/'analysis'/'summary.json',summary)
    with (root/'analysis'/'report.md').open('a') as f:f.write('\n## Parallel allocation coverage\n\n'+f"{len(index['artifacts'])}/{expected['artifacts']} artifact records, {resolved}/{expected['duels']} resolved duels. Status: {receipt['status']}. See parallel_status.json for shard states.\n")
    export_transcripts(root,limit=8)
    return summary

async def run_parallel(cfg,client,report,image,parent,*,workers=8,astra_limit=4,qwen_limit=4,modal_limit=6,stop_minutes=150,stages=('generate','duel'),heartbeat_seconds=45):
    """Run all task shards independently, bounded by provider and sandbox semaphores."""
    cfg.validate();parent=Path(parent);tids=cfg.task_ids()
    for name,val in [('workers',workers),('astra_limit',astra_limit),('qwen_limit',qwen_limit),('modal_limit',modal_limit)]:
        if type(val) is not int or not 1<=val<=8:raise ValueError(name+' must be integer 1..8')
    if stop_minutes is not None and (not isinstance(stop_minutes,(int,float)) or not math.isfinite(stop_minutes) or stop_minutes<=0):raise ValueError('Invalid wall clock cap')
    parent.mkdir(parents=True,exist_ok=True)
    design=dataclasses.asdict(cfg)
    for k in ('root_dir','api_cap_usd'):design.pop(k)
    signature={'design':design,'task_ids':tids,'model_specs':{k:dataclasses.asdict(v) for k,v in client.models.items()},
               'modal_image_id':image,'supervisor_sha256':hashlib.sha256(_SUPERVISOR.encode()).hexdigest(),
               'source_sha256':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(__file__).parent.glob('*.py'))},
               'budget_policy':'equal static task allocations; no borrowing; sum equals parent cap','allocation_policy':'filter full-profile allocation by task'}
    # Parent lock + immutable manifest. Existing shard locks are never auto-cleared.
    owner=Store(parent,signature,cfg.api_cap_usd);owner.acquire()
    start=time.monotonic();deadline=None if stop_minutes is None else start+stop_minutes*60
    try:
        if any((parent/'shards'/tid/'.active_run').exists() for tid in tids):
            raise RuntimeError('Shard lock present. Stop the old session and inspect uncertain receipts; do not auto-clear.')
        task_gate=asyncio.Semaphore(workers);sandbox_gate=asyncio.Semaphore(modal_limit)
        model_gates={'Astra':asyncio.Semaphore(astra_limit),'OpenWeight':asyncio.Semaphore(qwen_limit)}
        stop=asyncio.Event();experiments=[]
        # Exact per-task sandbox cap sums to parent cap; cap is a ceiling, not forecast.
        for i,tid in enumerate(tids):
            cap=cfg.api_cap_usd/len(tids)
            cases=cfg.sandbox_case_cap//len(tids)+(1 if i<cfg.sandbox_case_cap%len(tids) else 0)
            shard_cfg=dataclasses.replace(cfg,root_dir=str(parent/'shards'),run_id=tid,api_cap_usd=cap,sandbox_case_cap=cases)
            ex=ShardExperiment(shard_cfg,client,make_runner(cfg.mode,image),tid,report,model_gates,sandbox_gate,deadline,stop)
            # Keep previously observed state visible, even while a shard waits its turn.
            ex.update_progress('queued');experiments.append(ex)
        async def one(ex):
            async with task_gate:
                try:return await ex.run(stages)
                except Exception as exc:
                    print(f'[{ex.task_id}] orchestration error: {type(exc).__name__}: {exc}',flush=True)
                    ex.progress['state']='error';return dict(ex.progress)
        async def beat():
            while True:
                values=[e.progress for e in experiments];elapsed=(time.monotonic()-start)/60
                a=sum(v['generation_resolved'] for v in values);d=sum(v['duels_resolved'] for v in values);c=sum(v['duels_complete'] for v in values)
                req=sum(v['model_requests'] for v in values);cost=sum(v['usd'] for v in values)
                print(f'PARALLEL {elapsed:.1f} min | artifacts {a}/{10*len(tids)*cfg.repeat_count} | resolved duels {d}/{20*len(tids)*cfg.repeat_count} ({c} complete) | calls {req} | ${cost:.4f} | '+str({e.task_id:e.progress['state'] for e in experiments}),flush=True)
                await asyncio.sleep(heartbeat_seconds)
        pulse=asyncio.create_task(beat())
        try:await asyncio.gather(*(one(e) for e in experiments))
        finally:
            pulse.cancel();await asyncio.gather(pulse,return_exceptions=True)
        # Merge only after workers release their locks; no averaging shard-level statistics.
        return combined_snapshot(parent,cfg,experiments)
    finally:owner.release()
