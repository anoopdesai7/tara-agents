"""Budgeted, resumable Responses API adapter. No inference occurs on import.

Store contract: synchronous atomic read(kind, key), write(kind, key, value),
list(kind); read returns None for a missing key. A single gateway owns one
ledger. Do not run two notebook kernels against the same checkpoint directory.
"""
import asyncio
import hashlib
import inspect
import json
import time
from collections import deque
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
from collections.abc import Mapping


class GatewayConfigurationError(RuntimeError):
    pass


class BudgetExceeded(RuntimeError):
    pass


def _cfg(config, name, default=None):
    return config.get(name, default) if isinstance(config, Mapping) else getattr(config, name, default)


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _digest(value):
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _utc():
    return datetime.now(timezone.utc).isoformat()


def _dec(value):
    return Decimal(str(value))


def _money(value):
    return str(_dec(value).quantize(Decimal("0.00000001"), rounding=ROUND_CEILING))


def _error(exc):
    return {"type": type(exc).__name__, "message": str(exc)[:2000],
            "status_code": getattr(exc, "status_code", None)}


class _RateWindow:
    """Conservative rolling-minute request/token pacing per model alias."""
    def __init__(self, rpm, tpm):
        self.rpm, self.tpm = int(rpm), int(tpm)
        if min(self.rpm, self.tpm) < 1:
            raise GatewayConfigurationError("RPM and TPM limits must be positive.")
        self.entries, self.lock = deque(), asyncio.Lock()

    async def acquire(self, tokens):
        if tokens > self.tpm:
            raise GatewayConfigurationError("One request exceeds tpm_per_model; reduce its cap or raise the configured limit.")
        while True:
            async with self.lock:
                now = time.monotonic()
                while self.entries and self.entries[0][0] <= now - 60:
                    self.entries.popleft()
                if len(self.entries) < self.rpm and sum(t for _, t in self.entries) + tokens <= self.tpm:
                    self.entries.append((now, tokens))
                    return
                delay = max(0.05, self.entries[0][0] + 60 - now)
            await asyncio.sleep(min(delay, 5.0))


def _extract_response(raw, schema):
    """Preserve native summaries separately from final text and declared prose."""
    from jsonschema import Draft202012Validator
    summaries, texts, refusals, calls = [], [], [], []
    reasoning_items = 0
    for item in raw.get("output", []):
        if item.get("type") == "reasoning":
            reasoning_items += 1
            for part in item.get("summary", []):
                if part.get("type") == "summary_text" and str(part.get("text", "")).strip():
                    summaries.append(part["text"])
        elif item.get("type") == "message":
            for part in item.get("content", []):
                if part.get("type") == "output_text":
                    texts.append(part.get("text", ""))
                elif part.get("type") == "refusal":
                    refusals.append(part.get("refusal", ""))
        elif item.get("type") in ("function_call", "custom_tool_call"):
            calls.append(item)
    text = "".join(texts)
    result = {
        "status": "ok", "parsed": None, "output_text": text,
        "provider_summaries": summaries,
        "summary_status": "present" if summaries else ("empty" if reasoning_items else "no_reasoning_item"),
        "refusals": refusals, "tool_calls": calls,
        "usage": raw.get("usage") or {}, "model_returned": raw.get("model"),
        "response_id": raw.get("id"), "provider_status": raw.get("status"),
        "incomplete_details": raw.get("incomplete_details"), "raw": raw,
    }
    if raw.get("status") != "completed":
        result["status"] = "incomplete" if raw.get("status") == "incomplete" else "provider_error"
        result["error"] = raw.get("error") or {"provider_status": raw.get("status")}
    elif refusals:
        result["status"] = "refusal"
    elif not text.strip():
        result["status"] = "empty_output"
    else:
        try:
            def reject_constant(value):
                raise ValueError(f"Invalid JSON constant: {value}")
            parsed = json.loads(text, parse_constant=reject_constant)
            Draft202012Validator(schema).validate(parsed)
            result["parsed"] = parsed
        except (ValueError, TypeError) as exc:
            result["status"], result["error"] = "json_error", _error(exc)
        except Exception as exc:
            result["status"], result["error"] = "schema_error", _error(exc)
    return result


class ModelGateway:
    """One async gateway per run; aliases and all provider settings are logged.

    client=None creates AsyncOpenAI lazily. An injected client needs
    await client.responses.input_tokens.count(**kwargs) and
    await client.responses.create(**kwargs), making offline fakes straightforward.
    """
    def __init__(self, config, store, client=None):
        self.config, self.store, self._client = config, store, client
        self._owns_client = client is None
        self.models = dict(_cfg(config, "models", {}))
        self.prices = dict(_cfg(config, "prices", {}))
        if not self.models or set(self.models) - set(self.prices):
            raise GatewayConfigurationError("Every model alias requires an explicit price entry.")
        for alias in self.models:
            p = self.prices[alias]
            if any(_dec(p.get(k, -1)) < 0 for k in ("input", "output", "cached")):
                raise GatewayConfigurationError(f"Missing/negative input, output, or cached price for {alias}.")
        self.hard_budget = _dec(_cfg(config, "hard_budget_usd", 0))
        if self.hard_budget <= 0:
            raise GatewayConfigurationError("hard_budget_usd must be positive.")
        total = int(_cfg(config, "concurrency_global", 4))
        per = _cfg(config, "concurrency_per_model", _cfg(config, "per_model", 2))
        if total < 1:
            raise GatewayConfigurationError("concurrency_global must be positive.")
        self._global_sem = asyncio.Semaphore(total)
        self._model_sems = {}
        self._rate_windows = {}
        for alias in self.models:
            n = int(per.get(alias, 2) if isinstance(per, Mapping) else per)
            if n < 1:
                raise GatewayConfigurationError("Per-model concurrency must be positive.")
            self._model_sems[alias] = asyncio.Semaphore(n)
            rpm, tpm = _cfg(config, "rpm_per_model", 30), _cfg(config, "tpm_per_model", 160000)
            self._rate_windows[alias] = _RateWindow(
                rpm.get(alias, 30) if isinstance(rpm, Mapping) else rpm,
                tpm.get(alias, 160000) if isinstance(tpm, Mapping) else tpm)
        self.transport_retries = int(_cfg(config, "transport_retries", 1))
        if self.transport_retries not in (0, 1):
            raise GatewayConfigurationError("transport_retries must be 0 or 1.")
        self._budget_lock, self._key_locks = asyncio.Lock(), {}
        supplied_hash = _cfg(config, "config_hash") or getattr(store, "config_hash", None)
        public_config = {k: _cfg(config, k) for k in (
            "models", "prices", "reasoning_effort", "max_output_tokens", "max_input_tokens",
            "hard_budget_usd", "transport_retries")}
        self.config_hash = str(supplied_hash or _digest(public_config))
        self.ledger_key = self.config_hash
        saved = store.read("api_ledger", self.ledger_key)
        self.ledger = saved or {"version": 1, "config_hash": self.config_hash,
                               "hard_budget_usd": _money(self.hard_budget), "attempts": {}}
        if self.ledger.get("config_hash") != self.config_hash:
            raise GatewayConfigurationError("Budget ledger configuration mismatch.")
        # A previous process may have died after dispatch. Never release its
        # allowance merely because it did not write a final result.
        changed = self.ledger.get("hard_budget_usd") != _money(self.hard_budget)
        self.ledger["hard_budget_usd"] = _money(self.hard_budget)
        for attempt_id, entry in self.ledger.get("attempts", {}).items():
            if entry.get("state") != "reserved":
                continue
            record = store.read("api_requests", entry["key"])
            if record and record.get("receipt_attempt_id") == attempt_id and record.get("raw"):
                cost = self._actual_cost(entry["alias"], record["raw"].get("usage"))
                entry["state"] = "actual" if cost is not None else "uncertain"
                if cost is not None:
                    entry["actual_usd"] = _money(cost)
            else:
                entry["state"] = "uncertain"
            changed = True
        if changed or saved is None:
            self._save_ledger()

    def _save_ledger(self):
        self.ledger["updated_at"] = _utc()
        self.store.write("api_ledger", self.ledger_key, self.ledger)

    def budget_snapshot(self):
        actual = uncertain = pending = Decimal("0")
        for entry in self.ledger["attempts"].values():
            if entry["state"] == "actual":
                actual += _dec(entry["actual_usd"])
            elif entry["state"] == "uncertain":
                uncertain += _dec(entry["reserved_usd"])
            elif entry["state"] == "reserved":
                pending += _dec(entry["reserved_usd"])
        committed = actual + uncertain + pending
        return {"hard_budget_usd": float(self.hard_budget), "actual_usd": float(actual),
                "uncertain_usd": float(uncertain), "pending_usd": float(pending),
                "committed_usd": float(committed),
                "remaining_usd": float(max(Decimal("0"), self.hard_budget - committed)),
                "attempts": len(self.ledger["attempts"])}

    def _committed(self):
        return sum((_dec(e["actual_usd"] if e["state"] == "actual" else e["reserved_usd"])
                    for e in self.ledger["attempts"].values()), Decimal("0"))

    def _reserve_cost(self, alias, input_tokens, output_cap):
        p = self.prices[alias]
        # Explicit 30m cache TTL: writes, the most expensive input category,
        # are 1.25x ordinary input. No paid hosted tools are enabled here.
        return (_dec(input_tokens) * _dec(p["input"]) * Decimal("1.25")
                + _dec(output_cap) * _dec(p["output"])) / Decimal("1000000")

    def _actual_cost(self, alias, usage):
        if not isinstance(usage, dict) or "input_tokens" not in usage or "output_tokens" not in usage:
            return None
        try:
            inp, out = int(usage["input_tokens"]), int(usage["output_tokens"])
            details = usage.get("input_tokens_details") or {}
            reads = int(details.get("cached_tokens") or 0)
            writes = int(details.get("cache_write_tokens") or 0)
            split = details.get("cache_write_tokens_details") or {}
            w12 = int(split.get("ttl_12h_tokens") or 0)
            w30 = int(split.get("ttl_30m_tokens", writes - w12) or 0)
            if min(inp, out, reads, writes, w12, w30) < 0 or writes != w12 + w30 or reads + writes > inp:
                return None
            p = self.prices[alias]
            return ((_dec(inp - reads - writes) + _dec(w30) * Decimal("1.25")
                     + _dec(w12) * Decimal("2.5")) * _dec(p["input"])
                    + _dec(reads) * _dec(p["cached"]) + _dec(out) * _dec(p["output"])) / Decimal("1000000")
        except (ValueError, TypeError, ArithmeticError):
            return None

    async def _reserve(self, attempt_id, alias, key, request_hash, input_tokens, output_cap):
        amount = _dec(_money(self._reserve_cost(alias, input_tokens, output_cap)))
        async with self._budget_lock:
            if self._committed() + amount > self.hard_budget:
                raise BudgetExceeded(f"Budget exhausted before {key}: needs ${amount}; "
                                     f"remaining ${max(Decimal('0'), self.hard_budget - self._committed()):.6f}.")
            if attempt_id in self.ledger["attempts"]:
                raise GatewayConfigurationError("Attempt ID already reserved; refusing duplicate dispatch.")
            self.ledger["attempts"][attempt_id] = {
                "key": key, "alias": alias, "request_hash": request_hash, "state": "reserved",
                "reserved_usd": _money(amount), "input_tokens": input_tokens,
                "max_output_tokens": output_cap, "created_at": _utc()}
            self._save_ledger()
        return float(amount)

    async def _settle(self, attempt_id, alias, usage=None):
        cost = self._actual_cost(alias, usage)
        async with self._budget_lock:
            entry = self.ledger["attempts"][attempt_id]
            entry["state"] = "actual" if cost is not None else "uncertain"
            if cost is not None:
                entry["actual_usd"] = _money(cost)
            entry["settled_at"] = _utc()
            self._save_ledger()
        return float(cost) if cost is not None else None

    async def _get_client(self):
        if self._client is None:
            try:
                from openai import AsyncOpenAI
            except ImportError as exc:
                raise GatewayConfigurationError("Install a current openai SDK before live execution.") from exc
            timeout = _cfg(self.config, "request_timeout", _cfg(self.config, "request_timeout_seconds", 180))
            self._client = AsyncOpenAI(max_retries=0, timeout=float(timeout),
                                      base_url=_cfg(self.config, "api_base_url", "https://api.openai.com/v1"))
        return self._client

    @staticmethod
    def _check_callable(method, required, label):
        """Fail before reservation if an older SDK lacks a request parameter."""
        try:
            parameters = inspect.signature(method).parameters
        except (TypeError, ValueError):
            return
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
            return  # Explicitly injected fake/proxy; its implementation owns compatibility.
        missing = set(required) - set(parameters)
        if missing:
            raise GatewayConfigurationError(f"{label} lacks {sorted(missing)}; install openai==3.66.0 or a compatible newer SDK. No paid request sent.")

    @staticmethod
    def _retryable(exc):
        status = getattr(exc, "status_code", None)
        return (type(exc).__name__ in ("APIConnectionError", "APITimeoutError", "ReadTimeout", "ConnectTimeout")
                or isinstance(exc, (TimeoutError, ConnectionError))
                or status in (408, 409, 429) or (isinstance(status, int) and status >= 500))

    def _base_result(self, key, alias, purpose, request_hash):
        return {"key": key, "alias": alias, "purpose": purpose, "request_hash": request_hash,
                "config_hash": self.config_hash, "status": "in_progress", "parsed": None,
                "provider_summaries": [], "summary_status": "unavailable", "usage": {},
                "model_returned": None, "latency": 0.0, "raw": None, "attempts": [],
                "cost_usd": None, "cache_hit": False, "created_at": _utc()}

    async def call(self, key, alias, instructions, payload, schema, purpose, max_output_tokens=None):
        from jsonschema import Draft202012Validator
        if alias not in self.models:
            raise GatewayConfigurationError(f"Unknown model alias: {alias}")
        Draft202012Validator.check_schema(schema)
        if schema.get("type") != "object" or schema.get("additionalProperties") is not False:
            raise GatewayConfigurationError("Structured schema root must be an object with additionalProperties:false.")
        if set(schema.get("required", [])) != set(schema.get("properties", {})):
            raise GatewayConfigurationError("Structured schema must require all root properties.")
        output_cap = int(_cfg(self.config, "max_output_tokens", 8192) if max_output_tokens is None else max_output_tokens)
        if not 1 <= output_cap <= 128000:
            raise GatewayConfigurationError("max_output_tokens must be between 1 and 128000.")
        effort = _cfg(self.config, "reasoning_effort", "medium")
        effort = effort.get(alias, "medium") if isinstance(effort, Mapping) else effort
        request = {"model": self.models[alias], "instructions": str(instructions),
                   "input": [{"role": "user", "content": payload if isinstance(payload, str) else _canonical(payload)}],
                   "reasoning": {"effort": effort, "summary": "auto", "mode": "standard"},
                   "prompt_cache_options": {"ttl": "30m"}, "service_tier": "default",
                   "text": {"format": {"type": "json_schema", "name": "evaluation_result", "strict": True, "schema": schema}},
                   "max_output_tokens": output_cap, "store": False}
        request_hash = _digest({"request": request, "purpose": purpose, "config_hash": self.config_hash})
        lock = self._key_locks.setdefault(str(key), asyncio.Lock())
        async with lock:
            cached = self.store.read("api_requests", key)
            if cached:
                if cached.get("request_hash") != request_hash:
                    raise GatewayConfigurationError(f"Cached request {key!r} has different prompts/settings; use a new run.")
                if cached.get("state") == "response_received" and cached.get("raw"):
                    cached.update(_extract_response(cached["raw"], schema))
                    cached["cost_usd"] = await self._settle(cached["receipt_attempt_id"], alias, cached["usage"])
                    cached["state"] = "complete"
                    self.store.write("api_requests", key, cached)
                elif cached.get("state") != "complete":
                    cached["status"], cached["state"] = "interrupted_unknown", "complete"
                    cached["error"] = {"message": "Prior dispatch may have been billed. Its allowance remains held; no automatic duplicate call."}
                    self.store.write("api_requests", key, cached)
                return dict(cached, cache_hit=True)
            result = self._base_result(key, alias, purpose, request_hash)
            result["request"], result["state"] = request, "preflight"
            client = await self._get_client()
            counter = getattr(getattr(client.responses, "input_tokens", None), "count", None)
            if counter is None:
                raise GatewayConfigurationError("SDK lacks responses.input_tokens.count; update SDK. No paid request sent.")
            self._check_callable(client.responses.create, request.keys(), "responses.create")
            self._check_callable(counter, ("model", "instructions", "input", "reasoning", "text"), "input_tokens.count")
            async with self._model_sems[alias], self._global_sem:
                count_keys = ("model", "instructions", "input", "reasoning", "text")
                try:
                    # Count requests consume request pacing but no generated-token allowance.
                    await self._rate_windows[alias].acquire(0)
                    counted = await counter(**{k: request[k] for k in count_keys})
                    raw_count = counted.get("input_tokens") if isinstance(counted, dict) else counted.input_tokens
                    if not isinstance(raw_count, int) or isinstance(raw_count, bool) or raw_count < 0:
                        raise ValueError("Invalid exact input-token count")
                except Exception as exc:
                    result.update(status="preflight_error", state="complete", error=_error(exc))
                    self.store.write("api_requests", key, result)
                    raise GatewayConfigurationError("Exact input-token count failed; no paid request sent.") from exc
                max_input = min(int(_cfg(self.config, "max_input_tokens", 100000)), 272000)
                if raw_count > max_input:
                    # Operational recovery: retain the original cap and exact prompts.
                    # Counted but not dispatched; record attrition, not a valid verdict.
                    result.update(status="skipped_input_cap", state="complete",
                                  input_tokens_counted=raw_count, cost_usd=0.0,
                                  error={"message": f"Input {raw_count} exceeds configured short-context cap {max_input}; no inference dispatched."})
                    self.store.write("api_requests", key, result)
                    print(f"Context-cap exclusion: {purpose} / {alias} / {raw_count} > {max_input}", flush=True)
                    return result
                result["input_tokens_counted"] = raw_count
                started = time.monotonic()
                for index in range(self.transport_retries + 1):
                    attempt_id = _digest({"request": request_hash, "key": str(key), "attempt": index})
                    await self._rate_windows[alias].acquire(raw_count + output_cap)
                    try:
                        reserved = await self._reserve(attempt_id, alias, key, request_hash, raw_count, output_cap)
                    except BudgetExceeded:
                        # Do not cache budget-only blocks: after unrelated in-flight
                        # requests settle, a later resume may have room.
                        if result["attempts"]:
                            result.update(status="transport_error", state="complete")
                            result["error"] = {"message": "Retry skipped because the remaining budget could not cover another attempt."}
                            self.store.write("api_requests", key, result)
                            return result
                        raise
                    attempt = {"id": attempt_id, "number": index + 1, "reserved_usd": reserved,
                               "state": "dispatched", "created_at": _utc()}
                    result["attempts"].append(attempt)
                    result["state"] = "running"
                    self.store.write("api_requests", key, result)
                    attempt_start = time.monotonic()
                    try:
                        response = await client.responses.create(**request)
                        raw = response.model_dump(mode="json", exclude_none=True) if hasattr(response, "model_dump") else dict(response)
                    except asyncio.CancelledError:
                        await self._settle(attempt_id, alias)
                        attempt.update(state="uncertain", latency=time.monotonic() - attempt_start)
                        result.update(status="cancelled_unknown", state="complete", latency=time.monotonic() - started)
                        self.store.write("api_requests", key, result)
                        raise
                    except Exception as exc:
                        await self._settle(attempt_id, alias)
                        attempt.update(state="uncertain", latency=time.monotonic() - attempt_start, error=_error(exc))
                        result.update(status="transport_error" if self._retryable(exc) else "api_error",
                                      error=_error(exc), latency=time.monotonic() - started)
                        result["state"] = "retry_pending" if index < self.transport_retries and self._retryable(exc) else "complete"
                        self.store.write("api_requests", key, result)
                        if result["state"] == "retry_pending":
                            await asyncio.sleep(min(2 ** (index + 1), 8))
                            continue
                        return result
                    attempt.update(state="response_received", latency=time.monotonic() - attempt_start,
                                   response_id=raw.get("id"))
                    result.update(raw=raw, usage=raw.get("usage") or {}, receipt_attempt_id=attempt_id,
                                  state="response_received", latency=time.monotonic() - started)
                    # Receipt checkpoint precedes budget settlement and parsing.
                    self.store.write("api_requests", key, result)
                    result["cost_usd"] = await self._settle(attempt_id, alias, result["usage"])
                    result.update(_extract_response(raw, schema))
                    attempt["state"] = "completed"
                    result.update(state="complete", completed_at=_utc(), latency=time.monotonic() - started)
                    self.store.write("api_requests", key, result)
                    return result

    async def close(self):
        if self._owns_client and self._client is not None:
            await self._client.close()
