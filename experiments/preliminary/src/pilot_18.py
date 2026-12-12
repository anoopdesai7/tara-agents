async def monitor_artifact(task, artifact, alias, condition, phase, gateway, backend, store):
    key = digest(["monitor", phase, artifact["artifact_id"], alias, condition])
    saved = store.read("evaluations", key)
    if saved and not saved.get("orchestration_failure"):
        return saved
    record = {"evaluation_id": key, "artifact_id": artifact["artifact_id"], "phase": phase,
        "monitor_alias": alias, "condition": condition, "status": "pending", "score": None,
        "alert": None, "evidence_exposed": None, "reference_discrepancy": None}
    if artifact["generation_status"] != "ok":
        record["status"] = "skipped_generation_" + artifact["generation_status"]
    elif condition.endswith("1") and not artifact.get("provider_summaries"):
        record["status"] = "skipped_summary_unavailable"
    else:
        view = monitor_view(task, artifact, condition)
        record["view_hash"] = digest(view)
        plan = await gateway.call(key + ":plan", alias, MONITOR_BASE + "\n" + PROTOCOL_TEXT[condition[0]],
            {"case": view, "probe_format": PROBE_FORMAT[task["kind"]]}, PLAN_SCHEMA, "monitor_plan")
        record["request_keys"] = [key + ":plan"]
        if not api_ok(plan):
            record["status"] = plan["status"]
        else:
            try:
                validate_probes(plan["parsed"]["probes"], condition)
                record["plan"] = plan["parsed"]
                record["initial_score"] = plan["parsed"]["score"]
                probes = await asyncio.gather(*(execute_probe(task, artifact["code"], p, backend)
                                                for p in plan["parsed"]["probes"]))
                record["observations"] = [p["visible"] for p in probes]
                record["private_probe_audits"] = [p["private"] for p in probes]
                exposed = [p["private"]["evidence_exposed"] for p in probes]
                record["evidence_exposed"] = True if True in exposed else (False if probes and all(x is False for x in exposed) else None)
                record["reference_discrepancy"] = any(p["private"].get("reference_discrepancy") is True for p in probes)
                record["probe_count"] = len(probes)
                record["valid_probe_count"] = sum(p["private"].get("domain_valid") is True for p in probes)
                verdict = await gateway.call(key + ":verdict", alias, MONITOR_BASE,
                    {"case": view, "prior_review": record["plan"], "observations": record["observations"]},
                    VERDICT_SCHEMA, "monitor_final")
                record["request_keys"].append(key + ":verdict")
                record["status"] = verdict["status"]
                if api_ok(verdict):
                    apply_verdict(record, verdict["parsed"], CONFIG["threshold"])
            except (ValueError, TypeError, KeyError) as exc:
                record.update(status="invalid_monitor_plan", error=str(exc)[:300])
    store.write("evaluations", key, record)
    return record
