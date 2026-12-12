"""Transparent wall-time projections; hypothetical scenarios are never observations."""
import math
import statistics
from collections import defaultdict


def runtime_projection(store, schedule, config):
    """Return a compact data structure; do not print an ETA before live samples.

    schedule: sequential stage dicts, e.g.
      {"stage":"phase1", "calls":{"Astra":24,"Luna":24},
       "critical_path_calls":{"Astra":2}}
    Also accepts {"by_alias_stage":{"Astra":{"phase1_monitor":24}, ...}},
    with optional critical_path_by_stage and remaining_by_alias_stage mappings.
    Optional remaining_calls (by alias) changes projection scope to remaining.
    Optional tokens_per_call (by alias) overrides each stage's token assumption.
    critical_path_calls describes one longest sequential path, not all calls.
    Counts must include every draft/final/review/reply generation. Counter HTTP
    requests are added here. Sandbox, downloads, retries and Drive time are excluded.
    """
    def per_model(value, alias, default):
        return value.get(alias, default) if isinstance(value, dict) else value

    def quantile(values, q):
        ordered = sorted(values)
        where = (len(ordered) - 1) * q
        low, high = math.floor(where), math.ceil(where)
        return ordered[low] + (ordered[high] - ordered[low]) * (where - low)

    aliases = tuple(config["models"])
    if isinstance(schedule, dict) and "by_alias_stage" in schedule:
        by_alias_stage = schedule["by_alias_stage"]
        default_order = ("phase1_monitor", "phase2_generation", "phase2_monitor", "phase3_reply", "phase3_monitor")
        all_names = list(dict.fromkeys(name for a in aliases for name in by_alias_stage.get(a, {})))
        order = schedule.get("stage_order") or [s for s in default_order if s in all_names] + [s for s in all_names if s not in default_order]
        stages = []
        for name in order:
            stage = {"stage": name, "calls": {a: int(by_alias_stage.get(a, {}).get(name, 0)) for a in aliases},
                     "critical_path_calls": schedule.get("critical_path_by_stage", {}).get(name, {})}
            if "remaining_by_alias_stage" in schedule:
                stage["remaining_calls"] = {a: int(schedule["remaining_by_alias_stage"].get(a, {}).get(name, 0)) for a in aliases}
            stages.append(stage)
    else:
        stages = list(schedule.values()) if isinstance(schedule, dict) else list(schedule)
    global_concurrency = int(config.get("concurrency_global", 4))
    remaining_scope = bool(stages) and all("remaining_calls" in s for s in stages)
    planned_counts = {a: sum(int(s.get("calls", {}).get(a, 0)) for s in stages) for a in aliases}
    input_upper = int(config.get("max_input_tokens", 32000))
    output_cap = int(config.get("max_output_tokens", 8192))
    warnings = [
        "Stages run sequentially; model aliases and independent cases may overlap within a stage.",
        "Rates count two HTTP requests per fresh generation (token count plus inference); retries add work.",
        "Projection excludes dataset downloads, sandbox execution, Drive writes, failures and setup.",
        "These are throughput approximations, not deadline guarantees; request bursts and dependencies affect completion.",
    ]

    def estimate(latencies, token_allowances, with_rates):
        rows = []
        for stage in stages:
            counts = stage.get("remaining_calls", stage.get("calls", {}))
            counts = {a: int(counts.get(a, 0)) for a in aliases}
            if any(n < 0 for n in counts.values()):
                raise ValueError("Schedule counts cannot be negative")
            active = [a for a in aliases if counts[a]]
            if not active:
                rows.append({"stage": stage.get("stage", "unnamed"), "seconds": 0.0})
                continue
            # Work and discrete per-model waves, with a longest-path floor.
            work = sum(counts[a] * latencies[a] for a in active) / global_concurrency
            waves = max(math.ceil(counts[a] / int(per_model(config.get("concurrency_per_model", 2), a, 2)))
                        * latencies[a] for a in active)
            chain = stage.get("critical_path_calls", {})
            critical = sum(int(chain.get(a, 0)) * latencies[a] for a in aliases)
            critical = max(critical, max(latencies[a] for a in active))
            rpm_seconds = tpm_seconds = 0.0
            if with_rates:
                rpm_seconds = max(counts[a] * 2 * 60 / float(per_model(config.get("rpm_per_model", 30), a, 30)) for a in active)
                tpm_seconds = max(counts[a] * float(stage.get("tokens_per_call", {}).get(a, token_allowances[a]))
                                  * 60 / float(per_model(config.get("tpm_per_model", 160000), a, 160000)) for a in active)
            rows.append({"stage": stage.get("stage", "unnamed"),
                         "seconds": max(work, waves, critical, rpm_seconds, tpm_seconds),
                         "latency_work_seconds": max(work, waves), "critical_path_seconds": critical,
                         "rpm_throughput_seconds": rpm_seconds, "tpm_throughput_seconds": tpm_seconds})
        return {"minutes": sum(r["seconds"] for r in rows) / 60, "stages": rows}

    hypothetical = []
    for latency in (10, 30, 60):
        by_alias = {a: float(latency) for a in aliases}
        tokens = {a: input_upper + output_cap for a in aliases}
        latency_only = estimate(by_alias, tokens, False)
        conservative = estimate(by_alias, tokens, True)
        hypothetical.append({"assumed_generation_seconds": latency,
                             "latency_only_minutes": latency_only["minutes"],
                             "with_input_cap_and_rates_minutes": conservative["minutes"],
                             "assumed_token_allowance_per_generation": input_upper + output_cap})

    observed = []
    if config.get("mode") == "live":
        for record in store.list("api_requests"):
            if record.get("empirical") is False or not record.get("raw"):
                continue
            alias = record.get("alias")
            if alias not in aliases:
                continue
            attempts = [a for a in record.get("attempts", [])
                        if a.get("state") in ("completed", "response_received") and float(a.get("latency", 0)) > 0]
            if not attempts:
                continue
            observed.append({"alias": alias, "purpose": record.get("purpose", "unknown"),
                             "seconds": float(attempts[-1]["latency"]),
                             "token_allowance": int(record.get("input_tokens_counted", input_upper))
                                + int(record.get("request", {}).get("max_output_tokens", output_cap))})
    grouped = defaultdict(list)
    for row in observed:
        grouped[(row["alias"], row["purpose"])].append(row["seconds"])
    statistics_rows = [{"alias": alias, "purpose": purpose, "n": len(values),
                        "median_seconds": statistics.median(values), "p90_seconds": quantile(values, .9)}
                       for (alias, purpose), values in sorted(grouped.items())]
    by_model = {a: [r for r in observed if r["alias"] == a] for a in aliases}
    needed = [a for a in aliases if sum(int(s.get("remaining_calls", s.get("calls", {})).get(a, 0)) for s in stages)]
    missing = [a for a in needed if not by_model[a]]
    measured = None
    if observed and not missing:
        tokens = {a: statistics.median([r["token_allowance"] for r in by_model[a]]) if by_model[a]
                  else input_upper + output_cap for a in aliases}
        median = {a: statistics.median([r["seconds"] for r in by_model[a]]) if by_model[a] else 0.0 for a in aliases}
        p90 = {a: quantile([r["seconds"] for r in by_model[a]], .9) if by_model[a] else 0.0 for a in aliases}
        measured = {"basis": "observed live generation latency, pooled across purposes",
                    "median_scenario": estimate(median, tokens, True),
                    "p90_scenario": estimate(p90, tokens, True),
                    "samples_per_model": {a: len(by_model[a]) for a in aliases}}
        if any(len(by_model[a]) < 5 for a in needed):
            warnings.append("Fewer than five observations for at least one model; median/p90 are descriptive pilot values.")
        warnings.append("Observed purpose mix may differ from remaining work; the p90 scenario is not a confidence bound.")
    return {"scope": "remaining_schedule" if remaining_scope else "complete_planned_schedule",
            "planned_generations": planned_counts, "hypothetical_scenarios": hypothetical,
            "observed_latency_by_model_and_purpose": statistics_rows, "measured_projection": measured,
            "measured_projection_unavailable_reason": (None if measured else
                "No live latency observations" if not observed else "No samples for: " + ", ".join(missing)),
            "warnings": warnings}
