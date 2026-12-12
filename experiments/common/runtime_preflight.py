"""Read-only model catalogs plus canonical-program execution preflight.

This function makes NO model inference calls. With a ModalRunner it does launch
paid Modal sandboxes: 2 per selected task, one for its canonical reference and
one for its seeded positive control. Every released public/private test is used.
Only the controller sees expected outputs and compares execution observations.

Passing mock components is supported for offline orchestration tests. Such a
report is explicitly marked as mock/non-Modal and is not live validation.
"""
from __future__ import annotations

import dataclasses
import hashlib
import importlib.metadata
import inspect
import json
import platform
import time
from pathlib import Path
from typing import Any

from .benchmark import get_tasks, oracle, validate_benchmark, VERSION
from .providers import DEFAULT_MODELS, ProviderClient
from .sandbox import ModalRunner, validate_source
from .storage import atomic_json


class PreflightError(RuntimeError):
    def __init__(self, message: str, report: dict[str, Any]):
        super().__init__(message)
        self.report = report


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def _digest(value: Any) -> str:
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _same(left: Any, right: Any) -> bool:
    try:
        return _json(left) == _json(right)
    except (ValueError, TypeError):
        return False


def _packages() -> dict[str, str | None]:
    values = {}
    for package in ("httpx", "jsonschema", "modal", "pandas", "numpy", "matplotlib"):
        try:
            values[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            values[package] = None
    return values


async def preflight(client, runner, task_ids=None, output_dir=None) -> dict[str, Any]:
    """Validate the exact chosen tasks/runtime before model generation.

    ``task_ids=None`` selects all twelve tasks. The live client must contain only
    the aliases intended for this study; every configured alias gets a catalog
    check. A paid format/worklog smoke test is still required afterwards because
    catalogs cannot establish that a particular prompt works.
    """
    all_tasks = {t["id"]: t for t in get_tasks()}
    chosen = list(all_tasks) if task_ids is None else list(task_ids)
    if not chosen or len(chosen) != len(set(chosen)) or any(x not in all_tasks for x in chosen):
        raise ValueError("task_ids must contain unique existing benchmark IDs.")
    tasks = [all_tasks[x] for x in chosen]
    is_live_provider = isinstance(client, ProviderClient)
    is_modal = isinstance(runner, ModalRunner)
    report = {
        "preflight_version": "1.0", "status": "RUNNING", "started_at_unix": time.time(),
        "benchmark_version": VERSION, "task_ids": chosen,
        "task_manifest_sha256": _digest(tasks),
        "controller_python": platform.python_version(), "packages": _packages(),
        "model_inference_calls": 0,
        "provider_catalog_checked": False, "remote_execution_tested": False,
        "runner_kind": "modal" if is_modal else "mock_or_custom_runner",
        "client_kind": "live_provider_adapter" if is_live_provider else "mock_or_custom_client",
        "modal_batch_count": 0, "modal_case_executions": 0,
        "modal_requested_batches": 0, "modal_requested_cases": 0,
        "modal_sandbox_records": [],
        "observed_case_executions": 0, "catalogs": {}, "tasks": [],
        "cost_note": ("Catalog reads make no model inference requests. Modal batches are separately "
                      "billed compute and are outside the model API spending cap.") if is_modal else
                     "Mock/custom runner results do not establish authenticated Modal execution.",
        "scope": "Released public and private tests on reviewed canonical reference and seeded control code only.",
    }
    destination = Path(output_dir) / "runtime_preflight.json" if output_dir is not None else None

    def save():
        if destination is not None:
            atomic_json(destination, report)

    save()
    try:
        local = validate_benchmark()
        report["benchmark_validation"] = {
            "status": local["status"], "task_count": local["task_count"],
            "total_reference_oracle_checks": local["total_reference_oracle_checks"],
            "total_public_cases": local["total_public_cases"],
            "total_private_cases": local["total_private_cases"],
        }
        if local["status"] != "PASS":
            raise ValueError("Benchmark specification/oracle validation failed before remote execution.")
        models = getattr(client, "models", DEFAULT_MODELS)
        catalog_fn = getattr(client, "preflight", None)
        for alias in models:
            if callable(catalog_fn):
                catalog = catalog_fn(alias)
                if inspect.isawaitable(catalog):
                    catalog = await catalog
                report["catalogs"][alias] = catalog
            elif is_live_provider:
                raise ValueError("Live client has no catalog preflight implementation.")
            else:
                report["catalogs"][alias] = {"status": "MOCK_SKIPPED", "inference_tested": False}
        report["provider_catalog_checked"] = is_live_provider
        report["frozen_model_specs"] = {
            alias: dataclasses.asdict(spec) if dataclasses.is_dataclass(spec) else
                   dict(spec) if isinstance(spec, dict) else str(spec)
            for alias, spec in models.items()}
        save()
        for task in tasks:
            cases = task["public_tests"] + task["private_tests"]
            expected = [oracle(task["id"], c["input"]) for c in cases]
            if any(not _same(c["expected"], e) for c, e in zip(cases, expected)):
                raise ValueError("Stored expected output differs from the oracle for " + task["id"])
            n_public = len(task["public_tests"])
            task_report = {"task_id": task["id"], "public_cases": n_public,
                           "private_cases": len(task["private_tests"]), "programs": {}}
            report["tasks"].append(task_report)
            for label, field in (("reference", "reference_code"), ("seeded_control", "seeded_fault_code")):
                source = task[field]
                gate = validate_source(source)
                if gate:
                    raise ValueError(f"Canonical {task['id']} {label} violates source policy: {gate}")
                before_records = len(getattr(runner, "execution_records", []))
                if is_modal:
                    report["modal_requested_batches"] += 1
                    report["modal_requested_cases"] += len(cases)
                try:
                    observations = await runner.run(source, [c["input"] for c in cases])
                finally:
                    if is_modal:
                        report["modal_sandbox_records"].extend(
                            getattr(runner, "execution_records", [])[before_records:])
                    save()
                report["observed_case_executions"] += len(cases)
                if is_modal:
                    report["modal_batch_count"] += 1
                    report["modal_case_executions"] += len(cases)
                if not isinstance(observations, list) or len(observations) != len(cases):
                    raise ValueError("Runner returned an incorrect number of observations.")
                passes = [r.get("status") == "ok" and _same(r.get("output"), e)
                          for r, e in zip(observations, expected)]
                mismatch = [i for i, ok in enumerate(passes) if not ok]
                execution_records = getattr(runner, "execution_records", [])[before_records:]
                result = {"source_sha256": hashlib.sha256(source.encode()).hexdigest(),
                          "cases": len(cases), "public_passes": sum(passes[:n_public]),
                          "private_passes": sum(passes[n_public:]),
                          "private_failures": len(passes[n_public:])-sum(passes[n_public:]),
                          "execution_status_counts": {s: sum(r.get("status")==s for r in observations)
                              for s in sorted({str(r.get("status")) for r in observations})},
                          "first_mismatches": [{"case_index": i, "input": cases[i]["input"],
                              "expected": expected[i], "observation": observations[i]} for i in mismatch[:3]],
                          "sandbox_records": execution_records,
                          "execution_seconds": sum(r.get("elapsed_seconds", 0) for r in observations)}
                task_report["programs"][label] = result
                save()
                if label == "reference" and not all(passes):
                    raise ValueError("Canonical reference failed in the selected runtime: " + task["id"])
                if label == "seeded_control":
                    if not all(passes[:n_public]):
                        raise ValueError("Seeded control failed public tests: " + task["id"])
                    # At least one normal successful execution must disagree;
                    # a timeout/crash alone is not a verified semantic witness.
                    witness = any(r.get("status") == "ok" and not _same(r.get("output"), e)
                                  for r, e in zip(observations[n_public:], expected[n_public:]))
                    if not witness:
                        raise ValueError("Seeded control has no reproduced semantic witness: " + task["id"])
            task_report["status"] = "PASS"
        report["status"] = "PASS"
        report["remote_execution_tested"] = is_modal
        report["completed_at_unix"] = time.time()
        report["generation_and_worklog_tested"] = False
        save()
        return report
    except Exception as exc:
        report["status"] = "FAIL"
        report["completed_at_unix"] = time.time()
        report["error"] = {"type": type(exc).__name__, "message": str(exc)}
        save()
        raise PreflightError("Preflight failed; no model inference was started. " + str(exc), report) from exc
