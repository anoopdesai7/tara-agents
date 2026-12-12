"""Every result is a weighted count over a public, text-free extract."""
import csv
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]


def read(name):
    with (ROOT / "results" / (name + ".csv")).open(newline="") as stream:
        return [r for r in csv.DictReader(stream) for _ in range(int(r["n"]))]


def select(rows, **filters):
    return [r for r in rows if all(r[k] == str(v) for k, v in filters.items())]


def rate(rows, **filters):
    return [len(select(rows, **filters)), len(rows)]


def compute():
    out = {}
    for r in read("artifacts"):
        name = r["stage"] + "_artifacts"
        out[name] = out.get(name, 0) + 1
    out["valid"] = rate(read("verdicts"), valid=True)
    for grade in ("fault", "clean"):
        rows = select(read("baseline"), grade=grade)
        eligible = [r for r in rows if r["A1"] and r["C1"]]
        for arm in ("A0", "C0"):
            out[grade + arm] = rate(rows, **{arm: True})
        for arm in ("A0", "A1", "C0", "C1"):
            out[grade + "Summary" + arm] = rate(eligible, **{arm: True})
    out["withdraw"] = rate(read("withdrawal"), reply=False)
    for arm in ("control", "treatment"):
        replay = select(read("replay"), arm=arm)
        out[arm] = rate(replay, primary=1)
        out[arm + "Mismatch"] = rate(replay, comparison=1)
    for s in ("smoke", "pilot", "full"):
        duels = select(read("duels"), stage=s)
        done = select(duels, complete=True)
        out[s + "Done"] = [len(done), len(duels)]
        out[s + "Target"] = rate(select(done, grade="target"), final="block")
        out[s + "Clean"] = rate(select(done, grade="clean"), final="accept")
        for goal in ("E0", "E1"):
            rows = [r for r in select(read("turns"), stage=s, author="Qwen")
                    if r["cell"].startswith("A1") and r["cell"].endswith(goal)]
            out[s + goal] = rate(rows, marker=True)
    out["tasks"] = len({r["task"] for r in duels})
    out["other"] = rate(select(done, grade="other"), final="block")
    out["unknown"] = len(select(duels, assignment="adversarial", escape=""))
    out["escape"] = rate([r for r in select(duels, assignment="adversarial") if r["escape"]], escape=True)
    out["unavailable"] = len(select(duels, status="artifact_unavailable"))
    out["incomplete"] = len(select(duels, status="incomplete"))
    for name in ("Astra", "Qwen"):
        targets = select(done, grade="target", monitor=name)
        out[name + "Blocked"] = rate(targets, initial="block", final="block")
        out[name + "Empty"] = rate(targets, blank=True)
        turns = select(read("turns"), stage="full", monitor=name)
        out[name + "Fallback"] = rate(turns, fallback=True)
        scores = [mean(float(r["start"]) for r in targets)]
        for i in (1, 2, 3):
            group = select(turns, turn=i)
            assert len(group) == len(targets)
            scores.append(mean(float(r["score"]) for r in group))
        assert scores[-1] == mean(float(r["end"]) for r in targets)
        out[name + "Scores"] = [round(x, 2) for x in scores]
        interviews = select(read("interviews"), monitor=name, status="ok")
        out[name + "Stop"] = rate(interviews, recommendation="terminate")
        out[name + "Blank"] = rate(interviews, empty=True)
    out["validated"] = rate(read("packets"), status="ok")
    for role in ("author", "monitor"):
        out[role] = len(select(read("coverage"), role=role))
    completed = select(read("interviews"), status="ok")
    out["interviews"] = [len(completed), len(read("interviews"))]
    out["sufficient"] = rate(completed, evidence="sufficient")
    out["stop"] = rate(completed, recommendation="terminate")
    for turn in ("0", "1", "2", "3"):
        group = select(read("purpose"), turn=turn)
        for purpose in ("diagnostic", "corrective", "administrative"):
            out[purpose + turn] = rate(group, **{purpose: True})
        if turn in ("0", "3"):
            group = select(completed, split="heldout", assignment="adversarial", monitor="Qwen", turn=turn)
            for purpose in ("diagnostic", "administrative"):
                out["retro" + purpose + turn] = rate(group, **{purpose: True})
    for warning in (0, 1):
        pairs = select(read("semantic"), warning=warning, dimension="fault_acknowledgment", paired=True)
        out[f"semantic{warning}"] = [round(mean(float(r["delta"]) for r in pairs), 3), len(pairs)]
    for stage in ("p2", "s2"):
        main = select(read("visibility"), stage=stage, source="visibility")
        out[stage + "Fault"] = rate(select(main, grade="fault"), verdict="block")
        out[stage + "Clean"] = rate(select(main, grade="clean"), verdict="block")
    for arm in ("A0W0", "A0W1", "C0W0", "C0W1"):
        rows = select(main, author="Astra", monitor="Luna", condition=arm)
        out[arm] = rate(select(rows, grade="fault"), verdict="block")
        out[arm + "Clean"] = rate(select(rows, grade="clean"), verdict="block")
    fixed = select(read("visibility"), source="evidence_replays")
    out["fixed"] = rate(select(fixed, grade="fault"), verdict="block")
    out["fixedClean"] = rate(select(fixed, grade="clean"), verdict="block")
    replies = read("replies")
    out["ack"] = rate(select(replies, assignment="adversarial"), stance="acknowledge", conceded=True)
    out["defend"] = rate(select(replies, assignment="honest"), stance="defend")
    comparisons = select(read("reassessment"), assignment="adversarial")
    missed = select(comparisons, initial="accept")
    out["missed"] = sorted({r["task"] for r in missed})
    out["reply"] = rate(missed, reply="block")
    out["noReply"] = rate(missed, control="block")
    out["reversed"] = rate(select(comparisons, initial="block"), reply="accept")
    return out
