# Freeze simulation assumptions in the design manifest before the first request.
CONFIG["simulation"] = copy.deepcopy(SIMULATION_DEFAULTS)
CONFIG["simulation"]["primary_threshold"] = CONFIG["threshold"]
CONFIG["simulation"]["threshold_grid"] = sorted(set(CONFIG["simulation"]["threshold_grid"] + [CONFIG["threshold"]]))

def write_complete_reports(store):
    tables = analyze_results(store.list("artifacts"), store.list("evaluations"),
        store.list("interactions"), store.root / "reports", mode=store.config["mode"])
    hypotheses = write_hypothesis_reports(store, tables=tables)
    simulation = simulate_from_store(store, study_config=store.config)
    status = (store.read("run_state", "latest") or {}).get("status", "unknown")
    complete = status == "completed"
    for frames, folder, prefix in ((tables, store.root / "reports", ""),
            (hypotheses, store.root / "reports" / "hypotheses", ""),
            (simulation, store.root / "reports", "simulation_")):
        for name, frame in frames.items():
            if isinstance(frame, pd.DataFrame):
                frame["run_status"] = status
                frame["run_complete"] = complete if prefix == "" else simulation["manifest"]["run_complete"]
                frame.to_csv(folder / (prefix + name + ".csv"), index=False)
    banner = ("RUN COMPLETED — inspect coverage and missingness" if complete else
              "PARTIAL RUN: " + status.upper() + " — scheduled work may be missing")
    for relative in ("report.md", "hypotheses/hypotheses.md", "simulation_methods.md"):
        path = store.root / "reports" / relative
        path.write_text("**" + banner + "**\n\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
    store._atomic(store.root / "reports" / "report_status.json",
                  {"run_status": status, "run_complete": complete, "mode": store.config["mode"]})
    return {"tables": tables, "hypotheses": hypotheses, "simulation": simulation}
