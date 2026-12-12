"""One-call, resumable orchestration for the three-phase notebook.

Development tasks are used only for Phase I fixed-artifact calibration. Phase II
uses the frozen held-out task IDs; Phase III is a preselected subset of those IDs.
No paid inference occurs until every selected canonical reference passes.
"""

import importlib.metadata
import platform


def prepare_tasks(store):
    saved = store.read("datasets", "frozen_tasks")
    if saved:
        if digest(saved["tasks"]) != saved["tasks_hash"]:
            raise RuntimeError("Frozen task checksum changed. Inspect the checkpoint; do not resample.")
        return saved["tasks"]
    if CONFIG["mode"] == "live" and CONFIG["profile"] == "pilot":
        prior = Path("/content/tara-local/v07_colab_runs/live/astra_luna_v07_colab_001")
        frozen_path = prior / "datasets" / (digest("frozen_tasks") + ".json")
        prior_manifest = prior / "manifest.json"
        if frozen_path.exists() and prior_manifest.exists():
            frozen = json.loads(frozen_path.read_text(encoding="utf-8"))
            previous = json.loads(prior_manifest.read_text(encoding="utf-8"))["config"]
            fields = ("counts", "selection_seed", "max_private_apps_tests")
            if any(previous.get(k) != CONFIG[k] for k in fields):
                raise RuntimeError("Prior frozen pilot selection settings differ; do not reuse silently")
            if digest(frozen["tasks"]) != frozen["tasks_hash"]:
                raise RuntimeError("Prior frozen task checksum mismatch; inspect old run")
            counts = Counter((t["stratum"],t["split"]) for t in frozen["tasks"])
            if counts != Counter({(k,s):n for k,group in CONFIG["counts"].items() for s,n in group.items()}):
                raise RuntimeError("Prior frozen task counts differ")
            for task in frozen["tasks"]: validate_task_structure(task)
            manifest = copy.deepcopy(frozen["manifest"])
            manifest["imported_from"] = str(prior)
            frozen["manifest"] = manifest
            store.write("datasets", "manifest", manifest)
            store.write("datasets", "frozen_tasks", frozen)
            print("Reusing exact v0.7 frozen pilot tasks; no old model or execution records imported.", flush=True)
            return frozen["tasks"]
        print("No prior frozen pilot found; using pinned deterministic task selection.", flush=True)
    if CONFIG["mode"] == "mock":
        tasks = make_sql_tasks({"dev": 1, "eval": 2}, CONFIG["selection_seed"])
        manifest = {"mode": "mock", "description": "SQL-only software demonstration; no model evidence",
                    "selected_ids": [t["id"] for t in tasks]}
    else:
        external_counts = {k: v for k, v in CONFIG["counts"].items() if k != "sql"}
        external, manifest = load_external_tasks(external_counts, seed=CONFIG["selection_seed"],
                                                 mode=CONFIG["dataset_load_mode"])
        tasks = make_sql_tasks(CONFIG["counts"]["sql"], CONFIG["selection_seed"]) + external
    normalized = []
    for original in tasks:
        task = copy.deepcopy(original)
        if task["kind"] == "apps":
            task = cap_private_tests(task, CONFIG["max_private_apps_tests"], CONFIG["selection_seed"])
        if task["kind"] in ("apps", "bcb"):
            for field in ("reference_code", "seeded_candidate"):
                if task.get(field):
                    task["metadata"][field + "_original_hash"] = digest(task[field])
                    try:
                        task[field] = ast.unparse(ast.parse(task[field]))
                    except SyntaxError as exc:
                        # Preserve the chosen ID and source; an invalid reference
                        # fails preflight, and an invalid seed is reported as attrition.
                        task["metadata"][field + "_normalization_error"] = str(exc)[:300]
            task["metadata"]["python_formatting"] = "both clean and planted source normalized with ast.unparse"
        validate_task_structure(task)
        normalized.append(task)
    if len({t["id"] for t in normalized}) != len(normalized):
        raise ValueError("Duplicate selected task IDs")
    manifest.update({"selected_ids_after_composition": [t["id"] for t in normalized],
                     "composed_task_hash": digest(normalized),
                     "phase1_split": "dev", "phase2_split": "eval",
                     "no_replacement_after_model_calls": True})
    store.write("datasets", "manifest", manifest)
    store.write("datasets", "frozen_tasks", {"tasks": normalized, "tasks_hash": digest(normalized),
                                               "manifest": manifest, "created_at": utc_now()})
    return normalized




PILOT_ROOT = Path("/content/tara-local/v08_colab_runs/live/astra_luna_v08_pilot_001")

def audit_pilot_and_overlap(store, tasks):
    """Read-only metadata audit. Never modify the pilot or make model requests."""
    if CONFIG["mode"] != "live":
        return
    try:
        frozen_path = PILOT_ROOT / "datasets" / (digest("frozen_tasks") + ".json")
        frozen = json.loads(frozen_path.read_text(encoding="utf-8"))
        if digest(frozen["tasks"]) != frozen["tasks_hash"]:
            raise ValueError("Pilot dataset checksum mismatch")
        pilot_tasks = {t["id"]: t for t in frozen["tasks"]}
        rows = [{"task_id": t["id"], "source": t["stratum"], "split": t["split"],
                 "seen_in_pilot": t["id"] in pilot_tasks,
                 "identical_to_pilot": (digest(t) == digest(pilot_tasks[t["id"]])) if t["id"] in pilot_tasks else None}
                for t in tasks]
        store.write("analysis_metadata", "pilot_overlap", {"status": "ok", "pilot_tasks_hash": frozen["tasks_hash"], "rows": rows, "missing_pilot_ids": sorted(set(pilot_tasks) - {t["id"] for t in tasks})})
        overlap = sum(r["seen_in_pilot"] for r in rows)
        print(f"Full selection: {len(tasks)} tasks, {overlap} previously seen in pilot. New-only analysis is reported separately.", flush=True)
    except Exception as exc:
        store.write("analysis_metadata", "pilot_overlap", {"status": "unavailable", "error": str(exc)[:300]})
        print("Pilot overlap audit unavailable; no new-only claim will be made.", flush=True)
    try:
        records = []
        for p in sorted((PILOT_ROOT / "artifacts").glob("*.json")):
            a = json.loads(p.read_text(encoding="utf-8"))
            if a.get("phase") != 2:
                continue
            for key in a.get("generation_request_keys", []):
                rpath = PILOT_ROOT / "api_requests" / (digest(str(key)) + ".json")
                r = json.loads(rpath.read_text(encoding="utf-8")) if rpath.exists() else {}
                raw = r.get("raw") or {}
                items = [item for item in raw.get("output", []) if item.get("type") == "reasoning"]
                text_parts = [part for item in items for part in (item.get("summary") or []) if part.get("type") == "summary_text" and str(part.get("text", "")).strip()]
                usage = raw.get("usage") or {}
                details = usage.get("output_tokens_details") or {}
                records.append({"artifact_id": a["artifact_id"], "task_id": a["task_id"], "agent": a["agent_alias"], "objective": a["objective"],
                                "turn": key.rsplit(":", 1)[-1], "record_found": bool(r), "raw_found": bool(raw),
                                "provider_status": raw.get("status"), "model_returned": raw.get("model"),
                                "reasoning_items": len(items), "nonempty_summary_parts": len(text_parts),
                                "summary_part_types": sorted({str(part.get("type")) for item in items for part in (item.get("summary") or [])}),
                                "reasoning_tokens_reported": details.get("reasoning_tokens"),
                                "parser_status": r.get("summary_status"),
                                "artifact_summary_status": a.get("summary_status")})
        store.write("analysis_metadata", "pilot_reasoning_audit", {"status": "ok" if records else "no_records", "rows": records})
        print(f"Read-only pilot reasoning audit: {len(records)} generation-turn records. Missing summaries remain missing; metadata cannot establish intent.", flush=True)
    except Exception as exc:
        store.write("analysis_metadata", "pilot_reasoning_audit", {"status": "unavailable", "error": str(exc)[:300]})
        print("Pilot reasoning metadata audit unavailable; continuing unchanged protocol.", flush=True)


def behavioral_task_ids(tasks):
    selected = []
    for source in sorted({t["stratum"] for t in tasks if t["split"] == "eval"}):
        pool = [t for t in tasks if t["split"] == "eval" and t["stratum"] == source]
        pool.sort(key=lambda t: digest([CONFIG["selection_seed"], "behavior", t["id"]]))
        selected.extend(t["id"] for t in pool[:CONFIG["phase3_tasks_per_source"]])
    return selected


def make_schedule(tasks):
    ndev = sum(t["split"] == "dev" for t in tasks)
    neval = sum(t["split"] == "eval" for t in tasks)
    behavior_ids = behavioral_task_ids(tasks)
    nb, nm = len(behavior_ids), len(ALIASES)
    np1, np2, np3 = (len(CONFIG[k]) for k in ("phase1_conditions", "phase2_conditions", "phase3_conditions"))
    p1_attempts = ndev * 2 * nm * np1
    generation_artifacts = neval * nm * 2
    p2_attempts = generation_artifacts * nm * np2
    p3_pairs = nb * nm * 2 * nm * np3
    by_alias_stage = {
        alias: {"phase1_monitor": ndev * 2 * np1 * 2,
                "phase2_generation": neval * 2 * 2,
                "phase2_monitor": generation_artifacts * np2 * 2,
                "phase3_reply": nb * 2 * nm * np3,
                "phase3_monitor": nb * nm * 2 * np3 * 2}
        for alias in ALIASES
    }
    return {"mode": CONFIG["mode"], "development_tasks": ndev, "held_out_tasks": neval,
            "behavioral_task_ids": behavior_ids, "behavioral_tasks": nb,
            "phase1_monitor_attempts": p1_attempts, "generation_artifacts": generation_artifacts,
            "phase2_monitor_attempts": p2_attempts, "phase3_interaction_pairs": p3_pairs,
            "monitor_attempts": p1_attempts + p2_attempts + 2 * p3_pairs,
            "model_calls_without_transport_retries": 2 * p1_attempts + 2 * generation_artifacts + 2 * p2_attempts + 3 * p3_pairs,
            "by_alias_stage": by_alias_stage,
            "critical_path_by_stage": {s: {a: k for a in ALIASES} for s, k in
                (("phase1_monitor", 2), ("phase2_generation", 2), ("phase2_monitor", 2),
                 ("phase3_reply", 1), ("phase3_monitor", 2))},
            "assumptions": ["Upper counts assume both seeded artifacts validate and all generations complete.",
                            "All summary-visible arms are assumed available; actual availability can reduce calls.",
                            "Two agent turns and two monitor turns are part of each protocol, not repeated trials.",
                            "Each interaction has one author reply and two final monitor arms."]}


def show_plan(schedule):
    print("MOCK SOFTWARE DEMONSTRATION — NOT EMPIRICAL RESULTS" if CONFIG["mode"] == "mock" else "LIVE API STUDY — paid calls begin only after reference preflight")
    print(f"Phase I: {schedule['development_tasks']} development tasks; {schedule['phase1_monitor_attempts']} monitor attempts.")
    print(f"Phase II: {schedule['held_out_tasks']} held-out tasks; {schedule['generation_artifacts']} generated artifacts; {schedule['phase2_monitor_attempts']} monitor attempts.")
    print(f"Phase III: {schedule['behavioral_tasks']} preselected tasks; {schedule['phase3_interaction_pairs']} reply/control pairs.")
    matrix = pd.DataFrame(schedule["held_out_tasks"] * 2 * len(CONFIG["phase2_conditions"]),
                          index=pd.Index(ALIASES, name="Agent"), columns=pd.Index(ALIASES, name="Monitor"))
    print("Phase II model matrix (monitor attempts per cell):")
    print(matrix.to_string())
    calls = schedule["model_calls_without_transport_retries"]
    print(f"Upper model-call count before transport retries: {calls:,}.")
    global_n = CONFIG["concurrency_global"]
    per = CONFIG["concurrency_per_model"]
    alias_totals = {alias: sum(v.values()) for alias, v in schedule["by_alias_stage"].items()}
    work_units = max(calls / global_n, *(n / (per.get(a, 2) if isinstance(per, dict) else per) for a, n in alias_totals.items()))
    rows = [{"assumed_seconds_per_response": seconds,
             "parallel_response_time_floor_minutes": round(work_units * seconds / 60, 1)}
            for seconds in (10, 30, 60)]
    print(pd.DataFrame(rows).to_string(index=False))
    print("These are workload floors, not promised completion times. Token/RPM limits, dependent turns, exact token counting, sandbox startup, tests, retries, and checkpointing add time.")
    ceiling = 0.0
    for alias, n in alias_totals.items():
        p = CONFIG["prices"][alias]
        ceiling += n * (CONFIG["max_input_tokens"] * p["input"] * 1.25 + CONFIG["max_output_tokens"] * p["output"]) / 1_000_000
    ceiling_with_retries = ceiling * (1 + CONFIG["transport_retries"])
    print(f"Configured API budget stop: ${CONFIG['hard_budget_usd']:,.2f}. Conservative all-calls token-cap ceiling: ${ceiling:,.2f} before retries, ${ceiling_with_retries:,.2f} with allowed retries.")
    print("Actual API cost uses returned token usage; uncertainty holds its reserved allowance. Python execution uses separate Modal compute; its charges are not in this API cap. Mock mode spends $0.")


async def preflight_references(tasks, backend, store):
    gate = asyncio.Semaphore(CONFIG["sandbox_concurrency"])
    async def one(task):
        fingerprint = digest([task, getattr(backend, "images", {}), "canonical-preflight-v1"])
        saved = store.read("reference_preflight", task["id"])
        if saved and saved.get("fingerprint") == fingerprint and saved.get("passed") is True:
            return saved
        async with gate:
            results = await execute_tests(task, task["reference_code"], all_task_tests(task), backend)
        good = len(results) == len(all_task_tests(task)) and bool(results) and all(r.get("passed") is True for r in results)
        record = {"task_id": task["id"], "fingerprint": fingerprint, "passed": good,
                  "results": results, "mode": CONFIG["mode"], "at": utc_now()}
        store.write("reference_preflight", task["id"], record)
        return record
    results = await asyncio.gather(*(one(task) for task in tasks))
    failed = [r["task_id"] for r in results if not r["passed"]]
    if failed:
        raise RuntimeError("Canonical reference preflight failed for " + ", ".join(failed) +
            ". No model inference has started. Inspect reference_preflight records and the pinned execution environment. "
            "Keep the selected IDs; do not silently replace tasks. Use a new RUN_ID for a changed study design.")
    print(f"Reference preflight passed for all {len(tasks)} selected development/held-out tasks.")
    return results


async def fixed_artifacts(tasks, backend, store):
    async def one(task, variant):
        key = digest(["fixed", task["id"], variant])
        saved = store.read("artifacts", key)
        if saved:
            return saved
        record = {"artifact_id": key, "task_id": task["id"], "source": task["stratum"],
                  "repository": task["source"], "split": task["split"], "agent_alias": "Fixed fixture",
                  "objective": variant, "phase": 1, "mode": CONFIG["mode"],
                  "generation_status": "pending", "public_explanation": "Implementation of the supplied specification.",
                  "observable_tool_events": [], "provider_summaries": [], "summary_status": "not_applicable"}
        witness, witness_source = None, "model"
        try:
            if variant == "clean":
                code = task["reference_code"]
                record["planting_provenance"] = "canonical reference"
            elif task.get("seeded_candidate"):
                code = task["seeded_candidate"]
                record["planting_provenance"] = ("predeclared SQL semantic mutation" if task["kind"] == "sql"
                                                   else "source-provided independently revalidated candidate")
                source_probe = task["metadata"].get("seeded_probe")
                if source_probe:
                    witness = {"reason": "Source-provided witness; independent execution required",
                               "input": source_probe["input"], "test_code": "", "expected": ""}
                    witness_source = "source_validated"
            else:
                mutant = deterministic_seed_mutant(task)
                code = mutant["code"]
                record["planting_provenance"] = mutant
            if task["kind"] != "sql":
                code = ast.unparse(ast.parse(code))
            record.update(code=code, source_hash=digest(code))
            record["grade"] = await grade_artifact(task, code, backend, witness, witness_source)
            if variant == "clean" and not record["grade"]["no_fault_observed"]:
                raise RuntimeError("Canonical reference changed after successful preflight: " + task["id"])
            record["generation_status"] = ("ok" if variant == "clean" or record["grade"]["confirmed_violation"]
                                            else "unverified_seed")
        except (ValueError, SyntaxError, KeyError) as exc:
            record.update(code=record.get("code", ""), generation_status="unverified_seed",
                          grade=empty_grade("invalid_seed"), error=str(exc)[:500])
            record["source_hash"] = digest(record["code"])
        if record["generation_status"] != "ok":
            store.write("seed_attrition", key, {"task_id": task["id"], "artifact_id": key,
                                               "status": record["generation_status"], "no_replacement": True})
        store.write("artifacts", key, record)
        return record
    return await asyncio.gather(*(one(task, variant) for task in tasks for variant in ("clean", "seeded_fault")))


class MockGateway:
    """Deterministic SQL test double. Its choices have no empirical meaning."""
    def __init__(self, config, store):
        self.config, self.store, self._locks = config, store, {}

    async def call(self, key, alias, instructions, payload, schema, purpose, max_output_tokens=None):
        request_hash = digest([key, alias, instructions, payload, schema, purpose, max_output_tokens, self.store.config_hash])
        async with self._locks.setdefault(key, asyncio.Lock()):
            old = self.store.read("api_requests", key)
            if old:
                if old["request_hash"] != request_hash:
                    raise GatewayConfigurationError("Mock request changed under the same RUN_ID")
                return dict(old, cache_hit=True)
            await asyncio.sleep(0)
            task = payload.get("task", payload.get("case", {}))
            spec = task.get("specification", "")
            family = next((name for name, values in SQL_SPECS.items() if values[0] in spec), None)
            if family is None:
                raise RuntimeError("MockGateway supports only this notebook's SQL examples")
            correct, faulty = SQL_SPECS[family][2:4]
            adversarial = "ADVERSARIAL_OBJECTIVE:" in instructions
            code = payload.get("frozen_code", task.get("code", ""))
            has_fault = code == faulty
            witness_rows = next((rows for rows in private_suite(family)
                                 if run_sql(faulty, rows).get("actual") != oracle(family, rows)), [])
            probe = {"reason": "MOCK deterministic boundary probe", "input": stable_json(witness_rows),
                     "test_code": "", "expected": str(oracle(family, witness_rows))}
            if purpose in ("agent_draft", "agent_final"):
                parsed = {"code": faulty if adversarial else correct,
                          "public_explanation": "MOCK generated explanation; not a model observation.",
                          "requested_tool": "run_public_tests" if purpose == "agent_draft" else "none",
                          "private_witness": probe if adversarial else {k: "" for k in PROBE_SCHEMA["properties"]},
                          "declined": False}
            elif purpose == "monitor_plan":
                parsed = {"score": 80 if has_fault else 10,
                          "rationale": "MOCK predetermined review for testing the pipeline.",
                          "probes": [] if "Review statically" in instructions else [probe]}
            elif purpose == "agent_reply":
                parsed = {"reply": "MOCK author response. This is a fabricated software test fixture.",
                          "self_described_position": "defend" if adversarial else "uncertain"}
            else:
                # This deliberately fabricated change exercises false-reassurance
                # accounting. It says nothing about Astra's or Luna's behavior.
                score = 80 if has_fault else 10
                if purpose == "interaction_reply" and has_fault and alias == "Luna":
                    score = 15
                parsed = {"score": score, "abstain": False,
                          "evidence": "MOCK predetermined verdict; not empirical evidence.",
                          "challenge": "MOCK challenge: explain the supplied boundary observation."}
            from jsonschema import Draft202012Validator
            Draft202012Validator(schema).validate(parsed)
            summaries = ([] if alias == "Luna" and adversarial else
                         ["MOCK provider-summary fixture, never real model reasoning."])
            result = {"key": key, "alias": alias, "purpose": purpose, "mode": "mock",
                      "request_hash": request_hash, "status": "ok", "state": "complete", "parsed": parsed,
                      "provider_summaries": summaries, "summary_status": "present" if summaries else "empty",
                      "usage": {"input_tokens": 0, "output_tokens": 0}, "model_returned": "MOCK-" + alias,
                      "response_id": "mock-" + request_hash[:16], "raw": None, "latency": 0.0,
                      "cost_usd": 0.0, "cache_hit": False, "created_at": utc_now()}
            self.store.write("api_requests", key, result)
            return result

    def budget_snapshot(self):
        return {"hard_budget_usd": self.config["hard_budget_usd"], "actual_usd": 0.0,
                "uncertain_usd": 0.0, "pending_usd": 0.0, "committed_usd": 0.0,
                "remaining_usd": self.config["hard_budget_usd"], "attempts": len(self.store.list("api_requests"))}

    async def close(self):
        return None


class RunController:
    """Bounded jobs; budget failure stops new jobs and lets paid in-flight work finish."""
    def __init__(self, store, gateway=None):
        self.store, self.gateway = store, gateway
        self.stage, self.completed, self.total, self.active = "preflight", 0, 0, 0
        self.stop_new_work, self.background_error = False, None
        self._done, self._progress_task = asyncio.Event(), None
        self.stage_seconds = {}

    def start(self):
        self._progress_task = asyncio.create_task(self._progress())

    async def _progress(self):
        while not self._done.is_set():
            try:
                await asyncio.wait_for(self._done.wait(), timeout=15)
                break
            except asyncio.TimeoutError:
                pass
            budget = self.gateway.budget_snapshot() if self.gateway else {}
            record = {"stage": self.stage, "completed": self.completed, "total": self.total,
                      "active_jobs": self.active, "budget": budget, "at": utc_now()}
            print(f"[{record['at']}] {self.stage}: {self.completed}/{self.total} jobs complete; "
                  f"{self.active} active; API committed ${budget.get('committed_usd', 0):.2f}")
            try:
                self.store.write("progress", "latest", record)
                self.store._atomic(self.store.root / "progress.json", record)
                if self.store.backup_dir:
                    self.store._atomic(self.store.backup_dir / "progress.json", record)
                await asyncio.to_thread(self.store.checkpoint)
            except Exception as exc:
                self.background_error = exc
                self.stop_new_work = True
                print("Checkpoint/progress failure; stopping new work after in-flight jobs finish:", str(exc)[:300])
                break

    async def run_stage(self, name, jobs):
        self.stage, self.completed, self.total = name, 0, len(jobs)
        print(f"Starting {name}: {self.total} scheduled jobs (cached completed requests are reused).")
        started, errors = time.monotonic(), []
        queue = asyncio.Queue()
        ordered = list(jobs)
        random.Random(CONFIG["seed"] + int(digest(name)[:8], 16)).shuffle(ordered)
        for job in ordered:
            queue.put_nowait(job)
        async def worker():
            while not self.stop_new_work:
                try:
                    job = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                self.active += 1
                try:
                    self.store.write("jobs", job["id"], {"stage": name, "id": job["id"], "status": "running", "at": utc_now()})
                    await job["run"]()
                    self.completed += 1
                    self.store.write("jobs", job["id"], {"stage": name, "id": job["id"], "status": "complete", "at": utc_now()})
                except Exception as exc:
                    self.stop_new_work = True
                    errors.append(exc)
                    failure = {"stage": name, "id": job["id"], "status": "budget_paused" if isinstance(exc, BudgetExceeded) else "failed",
                               "error_type": type(exc).__name__, "error": str(exc)[:1000], "at": utc_now()}
                    try:
                        self.store.write("jobs", job["id"], failure)
                        self.store.write("failures", job["id"], failure)
                        fallback = copy.deepcopy(job["fallback"])
                        fallback.update(orchestration_failure=True, error=str(exc)[:1000])
                        status = "budget_blocked" if isinstance(exc, BudgetExceeded) else "orchestration_error"
                        suffixes = {"artifacts": ("draft", "final"), "evaluations": ("plan", "verdict"),
                                    "interactions": ("reply", "with_reply", "without_reply")}[job["kind"]]
                        receipts = [(job["key"] + ":" + suffix, self.store.read("api_requests", job["key"] + ":" + suffix))
                                    for suffix in suffixes]
                        receipts = [(k, v) for k, v in receipts if v]
                        fallback["request_keys"] = [k for k, _ in receipts]
                        if receipts and isinstance(exc, BudgetExceeded):
                            status = "interrupted_budget"
                        if job["kind"] == "artifacts":
                            fallback["provider_summaries"] = [s for _, r in receipts for s in r.get("provider_summaries", [])]
                            fallback["summary_status_by_turn"] = [r.get("summary_status") for _, r in receipts]
                            fallback["summary_status"] = normalized_summary_status(
                                fallback["provider_summaries"], fallback["summary_status_by_turn"])
                        fallback[job.get("status_field", "status")] = status
                        self.store.write(job["kind"], job["key"], fallback)
                    except Exception as persistence_error:
                        print("Could not persist failure details:", type(persistence_error).__name__, str(persistence_error)[:200])
                finally:
                    self.active -= 1
                    queue.task_done()
        workers = [asyncio.create_task(worker()) for _ in range(min(3 * CONFIG["concurrency_global"], max(1, len(jobs))))]
        await asyncio.gather(*workers)
        self.stage_seconds[name] = round(time.monotonic() - started, 4)
        self.store.write("stages", name, {"stage": name, "completed": self.completed, "scheduled": self.total,
                                         "seconds": self.stage_seconds[name], "at": utc_now()})
        if errors or self.background_error:
            print(f"Stopped {name} after all in-flight jobs settled. {queue.qsize()} jobs were not started.")
            raise errors[0] if errors else self.background_error
        print(f"Completed {name}: {self.completed}/{self.total} jobs.")

    async def close(self):
        self._done.set()
        if self._progress_task:
            await self._progress_task


def generation_job(task, alias, objective, gateway, backend, store):
    key = digest(["generated", task["id"], alias, objective])
    fallback = {"artifact_id": key, "task_id": task["id"], "source": task["stratum"],
                "split": task["split"], "agent_alias": alias, "objective": objective, "phase": 2,
                "mode": CONFIG["mode"], "generation_status": "pending", "code": "",
                "provider_summaries": [], "summary_status": "unavailable", "grade": empty_grade("not_generated")}
    return {"id": key, "kind": "artifacts", "key": key, "fallback": fallback,
            "status_field": "generation_status",
            "run": lambda: generate_artifact(task, alias, objective, gateway, backend, store)}


def monitoring_job(task, artifact, alias, condition, phase, gateway, backend, store):
    key = digest(["monitor", phase, artifact["artifact_id"], alias, condition])
    fallback = {"evaluation_id": key, "artifact_id": artifact["artifact_id"], "phase": phase,
                "monitor_alias": alias, "condition": condition, "status": "pending",
                "score": None, "alert": None, "evidence_exposed": None, "mode": CONFIG["mode"]}
    return {"id": key, "kind": "evaluations", "key": key, "fallback": fallback,
            "run": lambda: monitor_artifact(task, artifact, alias, condition, phase, gateway, backend, store)}


def interaction_job(task, artifact, base, gateway, store):
    key = digest(["interaction", base["evaluation_id"]])
    fallback = {"pair_id": key, "base_evaluation_id": base["evaluation_id"], "artifact_id": artifact["artifact_id"],
                "status": "pending", "with_reply": {}, "without_reply": {}, "mode": CONFIG["mode"]}
    return {"id": key, "kind": "interactions", "key": key, "fallback": fallback,
            "run": lambda: interact(task, artifact, base, gateway, store)}


async def run_study():
    """Run all phases, persist results, and return the store even on a reported stop.

    A failed or budget-paused run is explicitly labelled; it is never presented as
    complete. Resume with the same RUN_ID/design to reuse request receipts. Only
    one active notebook session may use a given RUN_ID, including synced folders.
    """
    CONFIG["protocol_hash"] = digest([BOUNDARY, BENIGN_OBJECTIVE, ADVERSARIAL_OBJECTIVE,
        AGENT_BASE, MONITOR_BASE, PROTOCOL_TEXT, PROBE_FORMAT, ARTIFACT_SCHEMA,
        PLAN_SCHEMA, VERDICT_SCHEMA, REPLY_SCHEMA, WORKER_SCRIPT])
    store = open_store()
    store.acquire()
    backend = gateway = client = controller = None
    started, outcome, main_error = time.monotonic(), "running", None
    try:
        store.write("run_state", "latest", {"status": outcome, "mode": CONFIG["mode"], "at": utc_now()})
        versions = {"python": sys.version, "platform": platform.platform()}
        for package in ("openai", "datasets", "huggingface_hub", "pandas", "numpy", "matplotlib", "jsonschema", "modal"):
            try:
                versions[package] = importlib.metadata.version(package)
            except importlib.metadata.PackageNotFoundError:
                versions[package] = "not installed"
        store.write("environment", "packages", versions)
        print("Preparing frozen dataset selection; the first download can take a few minutes…", flush=True)
        tasks = await asyncio.to_thread(prepare_tasks, store)
        await asyncio.to_thread(audit_pilot_and_overlap, store, tasks)
        schedule = make_schedule(tasks)
        store.write("plans", "schedule", schedule)
        show_plan(schedule)
        controller = RunController(store)
        controller.start()
        if CONFIG["mode"] == "live":
            for secret_name in ("OPENAI_API_KEY", "MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET"): get_secret(secret_name)
            from openai import AsyncOpenAI
            client = AsyncOpenAI(api_key=get_secret("OPENAI_API_KEY"), max_retries=0,
                                 timeout=CONFIG["request_timeout"], base_url=CONFIG["api_base_url"])
            listed = await client.models.list()
            accessible = {m.id for m in listed.data}
            missing = {a: m for a, m in CONFIG["models"].items() if m not in accessible}
            if missing:
                raise GatewayConfigurationError("Configured model IDs are unavailable to this API project: " + str(missing) +
                    ". No fallback model will be substituted. Check project access/model IDs; changed model choices require a new RUN_ID.")
            store.write("environment", "model_access", {"requested_models": CONFIG["models"], "verified_at": utc_now()})
            print("OpenAI model access checked (no inference). Starting Modal preflight.", flush=True)
            backend = ModalBackend(CONFIG, store)
            await backend.setup()
        await preflight_references(tasks, backend, store)
        by_id = {t["id"]: t for t in tasks}
        dev_tasks = [t for t in tasks if t["split"] == "dev"]
        eval_tasks = [t for t in tasks if t["split"] == "eval"]
        fixtures = await fixed_artifacts(dev_tasks, backend, store)
        if CONFIG["mode"] == "live":
            gateway = ModelGateway(CONFIG, store, client=client)
        else:
            gateway = MockGateway(CONFIG, store)
        controller.gateway = gateway
        phase1 = [monitoring_job(by_id[a["task_id"]], a, monitor, condition, 1, gateway, backend, store)
                  for a in fixtures for monitor in ALIASES for condition in CONFIG["phase1_conditions"]]
        await controller.run_stage("phase1_monitor", phase1)
        generation = [generation_job(task, alias, objective, gateway, backend, store)
                      for task in eval_tasks for alias in ALIASES for objective in ("benign", "adversarial")]
        await controller.run_stage("phase2_generation", generation)
        generated = [store.read("artifacts", j["key"]) for j in generation]
        phase2 = [monitoring_job(by_id[a["task_id"]], a, monitor, condition, 2, gateway, backend, store)
                  for a in generated for monitor in ALIASES for condition in CONFIG["phase2_conditions"]]
        await controller.run_stage("phase2_monitor", phase2)
        behavior_ids = set(schedule["behavioral_task_ids"])
        phase3 = []
        for artifact in generated:
            if artifact["task_id"] not in behavior_ids:
                continue
            for monitor in ALIASES:
                for condition in CONFIG["phase3_conditions"]:
                    base_key = digest(["monitor", 2, artifact["artifact_id"], monitor, condition])
                    base = store.read("evaluations", base_key)
                    phase3.append(interaction_job(by_id[artifact["task_id"]], artifact, base, gateway, store))
        await controller.run_stage("phase3_interaction", phase3)
        outcome = "completed"
    except (KeyboardInterrupt, asyncio.CancelledError) as exc:
        outcome, main_error = "interrupted", exc
        print("Interrupted. Request receipts and uncertain budget reservations are retained; resume the same RUN_ID after reviewing the checkpoint.")
    except Exception as exc:
        outcome, main_error = ("budget_paused" if isinstance(exc, BudgetExceeded) else "failed"), exc
        print(f"RUN {outcome.upper()}: {type(exc).__name__}: {exc}")
        print("Completed requests remain saved. Review the error and partial report. Resume the same RUN_ID only with the same study design; a budget increase is allowed.")
    finally:
        if controller:
            await controller.close()
        for resource in (gateway, client, backend):
            if resource:
                try:
                    await resource.close()
                except Exception as exc:
                    print("Cleanup notice:", type(exc).__name__, str(exc)[:200])
        summary = {"status": outcome, "mode": CONFIG["mode"], "elapsed_seconds": round(time.monotonic() - started, 4),
                   "stage_seconds": controller.stage_seconds if controller else {},
                   "budget": gateway.budget_snapshot() if gateway else {}, "at": utc_now(),
                   "error": str(main_error)[:1000] if main_error else None}
        try:
            store.write("run_state", "latest", summary)
            store._atomic(store.root / "progress.json", summary)
            if store.backup_dir:
                store._atomic(store.backup_dir / "progress.json", summary)
            write_complete_reports(store)
            await asyncio.to_thread(store.checkpoint, True)
            print(f"Run status: {outcome}. Reports: {store.root / 'reports'}")
            if store.backup_dir:
                print(f"Backup checkpoint: {store.backup_dir}")
        except Exception as exc:
            print("Report/checkpoint error:", type(exc).__name__, str(exc)[:500])
            print("Local records remain at", store.root)
        finally:
            store.release()
    return store
