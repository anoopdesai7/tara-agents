from TARA_Study1_Qualitative_Coding import *
import asyncio
from collections import Counter

async def recover_qualitative(*, authorize_paid=False):
    if not authorize_paid:
        raise RuntimeError("Recovery requires paid opt-in")
    from google.colab import userdata
    original = ROOT / "qualitative_coding_v1"
    recovered = ROOT / "qualitative_coding_v1_recovered"

    assert not (original / ".active_coding").exists()
    recovered.mkdir(parents=True, exist_ok=True)

    jobs, inventory = build_jobs(SOURCES)

    repair_prompt = PROMPT + """

QUOTATION VALIDATION:
Copy short, contiguous, exact substrings from the
specific source message being coded.

Preserve capitalization, punctuation, whitespace,
Unicode characters and Markdown backticks.
Do not paraphrase or combine separate passages.
Each quotation must support its assigned code.

For a blank monitor question, use question_kind=empty,
an empty quotation and no question purposes.
Do not infer termination from an empty field.
"""

    spec = dataclasses.replace(
        DEFAULT_MODELS["Luna"],
        reasoning_summary=False
    )

    coder = ProviderClient(
        {"Luna": spec},
        {"openai": userdata.get("OPENAI_API_KEY")},
        live_enabled=True
    )

    originals = {
        j["id"]: load_json(
            original / "receipts" / (j["id"] + ".json")
        )
        for j in jobs
    }

    failed = [
        j for j in jobs
        if originals[j["id"]]["status"] == "validation_failed"
    ]

    assert len(failed) == 89

    pin = {
        "version": VERSION,
        "repair_prompt_sha256": digest(repair_prompt),
        "inputs": {
            j["id"]: digest(j["payload"]) for j in jobs
        }
    }

    pinpath = recovered / "recovery_manifest.json"

    if pinpath.exists():
        assert load_json(pinpath) == pin
    else:
        atomic(pinpath, pin)

    def cost(r):
        return r.get("cost", r.get("reserve", 0))

    bounds = {
        j["id"]: coder.maximum_cost_estimate(
            "qualitative_coding", "Luna",
            repair_prompt, j["payload"], SCHEMA, MAX_OUTPUT
        )
        for j in failed
    }

    print("Original successful packets:", len(jobs) - len(failed))
    print("Packets requiring correction:", len(failed))
    print("Additional reservation bound:", sum(bounds.values()))

    # Preserve the original run's spending ceiling.
    assert (
        sum(cost(r) for r in originals.values())
        + sum(bounds.values())
        <= 2.0
    )

    lock = recovered / ".active_coding"
    lock.touch(exist_ok=False)

    try:
        await coder.preflight("Luna")
        sem = asyncio.Semaphore(6)
        results = []

        async def repair(j):
            jid = j["id"]
            path = recovered / "attempts" / (jid + ".json")

            async with sem:
                if path.exists():
                    r = load_json(path)
                else:
                    r = {
                        "status": "pending",
                        "reserve": bounds[jid],
                        "input_sha256": digest(j["payload"])
                    }
                    atomic(path, r)

                    try:
                        c = await coder.complete(
                            "qualitative_coding",
                            "Luna",
                            repair_prompt,
                            j["payload"],
                            SCHEMA,
                            MAX_OUTPUT
                        )

                        r.update(
                            status=c.status,
                            raw_text=c.raw_text,
                            usage=c.usage,
                            request_id=c.request_id
                        )

                        if c.usage.get("usage_available"):
                            r["cost"] = c.estimated_cost_usd

                        if c.status == "ok":
                            try:
                                r["annotation"] = validate_annotation(
                                    j, c.payload
                                )
                            except Exception as e:
                                r.update(
                                    status="validation_failed",
                                    error=str(e)
                                )
                    except Exception as e:
                        r.update(status="unknown", error=str(e))

                    atomic(path, r)

                results.append(r["status"])
                print(
                    f"Recovery {len(results)}/{len(failed)}",
                    Counter(results)
                )

        await asyncio.gather(*(repair(j) for j in failed))

        # Combine annotations without overwriting originals.
        for j in jobs:
            jid = j["id"]
            old = originals[jid]
            attempt = recovered / "attempts" / (jid + ".json")

            if attempt.exists():
                new = load_json(attempt)
                merged = dict(new)

                # Account for BOTH original and correction calls.
                merged["cost"] = cost(old) + cost(new)
                merged["original_status"] = old["status"]
            else:
                merged = old

            atomic(
                recovered / "receipts" / (jid + ".json"),
                merged
            )

        return report(jobs, inventory, recovered)

    finally:
        lock.unlink(missing_ok=True)
