REPORTS = write_complete_reports(STORE)
TABLES = REPORTS["tables"]
display(Markdown("## H1, H2 and H3"))
for name in ("h1_effects", "h2_effects", "h3_effects"):
    frame = REPORTS["hypotheses"].get(name, pd.DataFrame())
    display(Markdown("### " + name.replace("_", " ").upper()))
    if not frame.empty and "scope" in frame:
        display(frame[frame.scope.eq("pooled")].head(20))
    else:
        display(frame)
for name in ("artifact_outcomes", "summary_coverage", "monitor_metrics", "interaction_effects", "data_quality_issues"):
    display(Markdown("### " + name.replace("_", " ").title()))
    display(TABLES[name].head(24))
for section in ("hypotheses", "simulation"):
    display(Markdown("## " + section.title()))
    result = REPORTS[section]
    if isinstance(result, dict):
        for name, value in result.items():
            if isinstance(value, pd.DataFrame):
                display(Markdown("### " + name.replace("_", " ").title()))
                display(value.head(20))
from IPython.display import Image as DisplayImage
for figure in REPORTS["simulation"].get("manifest", {}).get("plots", []):
    display(DisplayImage(filename=str(STORE.root / "reports" / figure)))
print("Run status:", (STORE.read("run_state", "latest") or {}).get("status"))
print("All reports:", STORE.root / "reports")
STORE.checkpoint(force=True)

# Extra reports: distinguish independent new task families from repeated pilot tasks.
def write_full_followup_reports(store, report):
    root = store.root / "reports"
    overlap = store.read("analysis_metadata", "pilot_overlap") or {}
    reason = store.read("analysis_metadata", "pilot_reasoning_audit") or {}
    if reason.get("rows"):
        reason_df = pd.DataFrame(reason["rows"])
        reason_df.to_csv(root / "pilot_reasoning_raw_metadata_audit.csv", index=False)
        print("Pilot raw reasoning audit (generation turns; no hidden reasoning reconstruction):")
        display(reason_df.groupby(["agent", "objective", "turn", "parser_status"], dropna=False).size().rename("n").reset_index())
    if overlap.get("status") != "ok":
        return
    overlap_df = pd.DataFrame(overlap["rows"])
    overlap_df.to_csv(root / "pilot_task_overlap.csv", index=False)
    display(overlap_df.groupby(["source", "split", "seen_in_pilot"]).size().rename("tasks").reset_index())
    h = report["hypotheses"]
    status = (store.read("run_state", "latest") or {}).get("status", "unknown")
    iterations = int(store.config.get("bootstrap_iterations", 1000))
    groups = {"new_only": set(overlap_df.loc[~overlap_df.seen_in_pilot, "task_id"]),
              "pilot_overlap": set(overlap_df.loc[overlap_df.seen_in_pilot, "task_id"])}
    for name, ids in groups.items():
        for hypothesis, key in (("H1", "h1_pairs"), ("H2", "h2_pairs"), ("H3", "h3_four_arm_pairs")):
            frame = h.get(key, pd.DataFrame())
            if frame.empty or "task_id" not in frame:
                continue
            frame = frame[frame.task_id.isin(ids)]
            if frame.empty:
                continue
            effects = (_hyp_h3_report(frame, iterations)[0] if hypothesis == "H3" else _hyp_pair_report(frame, hypothesis, iterations))
            effects["followup_subset"] = name
            effects["run_status"] = status
            effects["run_complete"] = status == "completed"
            effects.to_csv(root / f"{hypothesis.lower()}_{name}_effects.csv", index=False)
    print("Follow-up subset reports saved; these are descriptive sensitivity analyses, not independent trials within a task.")

write_full_followup_reports(STORE, REPORTS)
