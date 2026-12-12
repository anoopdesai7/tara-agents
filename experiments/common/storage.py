"""Atomic records, request identity, and conservative spending reservations."""
from __future__ import annotations
import json
import math
import os
import time
from pathlib import Path

class BudgetStop(RuntimeError):
    pass

class UncertainRequest(RuntimeError):
    pass

def money(value, label="Amount"):
    if (not isinstance(value, (int, float)) or isinstance(value, bool)
            or not math.isfinite(value) or value < 0):
        raise ValueError(label + " must be a finite nonnegative number")
    return float(value)

def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)

class Store:
    def __init__(self, directory, manifest, budget_cap):
        self.cap = money(budget_cap, "API cap")
        self.root = Path(directory)
        self.root.mkdir(parents=True, exist_ok=True)
        p = self.root / "manifest.json"
        if p.exists():
            if json.loads(p.read_text()) != manifest:
                raise ValueError("Run design changed. Use a new run_id; previous records remain intact.")
        else:
            atomic_json(p, manifest)
        self.lock = self.root / ".active_run"

    def acquire(self):
        try:
            fd = os.open(self.lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise RuntimeError("Run active or a prior session disconnected. Stop the old session, "
                "inspect pending requests, then explicitly release the stale run lock.")
        with os.fdopen(fd, "w") as f:
            f.write(str(time.time()))

    def release(self):
        self.lock.unlink(missing_ok=True)

    def get(self, group, key):
        p = self.root / group / f"{key}.json"
        return json.loads(p.read_text()) if p.exists() else None

    def put(self, group, key, value):
        atomic_json(self.root / group / f"{key}.json", value)

    def all(self, group):
        return [json.loads(p.read_text()) for p in sorted((self.root / group).glob("*.json"))]

    def committed(self):
        total = sum(money(r.get("charged_or_reserved_usd", 0), "Ledger amount")
                    for r in self.all("requests"))
        return money(total, "Committed total")

    def reserve(self, key, request, maximum):
        maximum = money(maximum, "Request reservation")
        old = self.get("requests", key)
        if old:
            if old["status"] in ("pending", "unknown"):
                raise UncertainRequest("Possibly billed request lacks a confirmed receipt; "
                    "automatic replay is disabled. Inspect requests/ and your provider dashboard.")
            return old
        if any(r.get("price_reservation_exceeded",False) for r in self.all("requests")):
            raise BudgetStop("A prior charge exceeded its reservation. Review provider prices and "
                             "start a new run with corrected bounds before more inference.")
        if self.committed() + maximum > self.cap + 1e-9:
            raise BudgetStop(f"API spending stop: committed/reserved ${self.committed():.2f}, "
                f"next reservation ${maximum:.2f}, cap ${self.cap:.2f}. "
                "Completed records are saved. Review usage before raising the cap and resuming.")
        self.put("requests", key, {"status": "pending", "request": request,
            "reserved_usd": maximum, "charged_or_reserved_usd": maximum,
            "started_at": time.time()})
        return None

    def finish(self, key, response, cost):
        cost = money(cost, "Reported request cost")
        r = self.get("requests", key)
        reserved = money(r["reserved_usd"], "Original reservation")
        r.update(status="completed", response=response,
            charged_or_reserved_usd=cost, completed_at=time.time(),
            price_reservation_exceeded=cost > reserved + 1e-9)
        self.put("requests", key, r)
        if cost > reserved + 1e-9 or self.committed() > self.cap + 1e-9:
            raise BudgetStop("Reported charge exceeded price reservation. Results saved; "
                             "further calls stopped. Check provider prices.")

    def uncertain(self, key, error, metadata=None):
        r = self.get("requests", key)
        r.update(status="unknown", error=str(error), completed_at=time.time())
        if metadata is not None:
            r["provider_failure_metadata"] = metadata
        self.put("requests", key, r)

    def summary(self):
        req = self.all("requests")
        return {"api_cap_usd": self.cap, "charged_or_reserved_usd": self.committed(),
            "request_count": len(req),
            "completed_requests": sum(r["status"] == "completed" for r in req),
            "unknown_or_pending": sum(r["status"] in ("unknown", "pending") for r in req)}
