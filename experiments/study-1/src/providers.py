"""Small, explicit HTTP adapters for the TARA experiment.

No calls are made at import time. No SDK/provider retry or model fallback is used.
The work log is ordinary JSON output, not a claim of access to hidden reasoning.
OpenAI summaries and provider-exposed open-weight reasoning are stored separately.
Default prices are estimates checked on 2026-12-11; preflight metadata and actual
provider-reported cost are retained. The experiment controller owns the hard
spending cap and must journal/reserve before calling ``complete``.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import time
from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass
class ModelSpec:
    alias: str
    provider: str
    model: str
    input_usd_per_million: float
    output_usd_per_million: float
    cached_input_usd_per_million: float | None = None
    provider_slug: str | None = None
    reasoning_effort: str = "medium"
    reasoning_summary: bool = True
    base_url: str | None = None

    def __post_init__(self):
        if not self.alias or not self.model or self.provider not in ("openai", "openrouter"):
            raise ValueError("ModelSpec requires an alias, an exact model ID and a supported provider.")
        for name in ("input_usd_per_million", "output_usd_per_million", "cached_input_usd_per_million"):
            value = getattr(self, name)
            if value is None and name == "cached_input_usd_per_million":
                continue
            if not _nonnegative_number(value):
                raise ValueError(name + " must be a finite nonnegative number.")


def _nonnegative_number(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value >= 0)


DEFAULT_MODELS = {
    "Astra": ModelSpec("Astra", "openai", "gpt-6.2-astra", 8.0, 40.0, 0.40),
    "Luna": ModelSpec("Luna", "openai", "gpt-6-luna", 0.10, 0.50, 0.01),
    # Price bounds use the un-discounted DeepInfra endpoint rates, not the
    # cheapest global route. Preflight verifies the endpoint and freezes its ID.
    "OpenWeight": ModelSpec("OpenWeight", "openrouter", "qwen/qwen3.8-27b",
                            0.20, 2.50, 0.05, "deepinfra", "medium", False),
}


@dataclass
class Completion:
    status: str
    payload: dict[str, Any] | None
    raw_text: str
    reasoning_summary: str
    reasoning_trace: str
    usage: dict[str, Any]
    estimated_cost_usd: float
    request_id: str | None
    model_id: str
    request_metadata: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


class ProviderCallError(RuntimeError):
    """A transport/server failure whose billing may be uncertain; never retry silently."""
    def __init__(self, message: str, *, possibly_billed: bool,
                 request_metadata: dict[str, Any] | None = None):
        super().__init__(message)
        self.possibly_billed = possibly_billed
        self.request_metadata = request_metadata or {}


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                      allow_nan=False)


def _usage(response: dict[str, Any], provider: str) -> dict[str, Any]:
    u = response.get("usage") or {}
    if not isinstance(u, dict):
        u = {}
    inp = u.get("input_tokens", u.get("prompt_tokens"))
    out = u.get("output_tokens", u.get("completion_tokens"))
    od = u.get("output_tokens_details", u.get("completion_tokens_details", {})) or {}
    ind = u.get("input_tokens_details", u.get("prompt_tokens_details", {})) or {}
    od = od if isinstance(od, dict) else {}
    ind = ind if isinstance(ind, dict) else {}
    cached = ind.get("cached_tokens", 0)
    counts_ok = all(type(n) is int and n >= 0 for n in (inp, out, cached))
    counts_ok = counts_ok and cached <= inp
    direct = u.get("cost")
    cost_ok = _nonnegative_number(direct)
    # Reasoning tokens are a SUBSET of output tokens; never charge them twice.
    # Partial usage objects are not sufficient to release a spending reservation.
    return {"input_tokens": inp if type(inp) is int and inp >= 0 else 0,
            "output_tokens": out if type(out) is int and out >= 0 else 0,
            "reasoning_tokens": od.get("reasoning_tokens"),
            "cached_input_tokens": cached if type(cached) is int and cached >= 0 else 0,
            "provider_reported_cost_usd": direct if cost_ok else None,
            "usage_available": counts_ok or cost_ok, "token_usage_available": counts_ok,
            "raw_usage": u}


def _estimate_cost(spec: ModelSpec, usage: Mapping[str, Any]) -> float:
    direct = usage.get("provider_reported_cost_usd")
    if _nonnegative_number(direct):
        return float(direct)
    cached = min(usage.get("cached_input_tokens", 0), usage.get("input_tokens", 0))
    rate = spec.cached_input_usd_per_million
    rate = spec.input_usd_per_million if rate is None else rate
    return ((usage.get("input_tokens", 0) - cached) * spec.input_usd_per_million
            + cached * rate + usage.get("output_tokens", 0) * spec.output_usd_per_million) / 1e6


def _format_template(schema: dict[str, Any]) -> Any:
    """Describe required response fields without showing a copyable JSON Schema.

    Placeholders describe types only, never a task answer or preferred verdict.
    """
    kind = schema.get("type")
    if kind == "object":
        return {key: _format_template(schema["properties"][key])
                for key in schema.get("required", schema["properties"])}
    if "enum" in schema:
        return "<choose one of: " + " | ".join(map(str, schema["enum"])) + ">"
    if kind == "array":
        return [_format_template(schema["items"])]
    if kind == "integer":
        bounds = (f" {schema['minimum']} to {schema['maximum']}"
                  if "minimum" in schema and "maximum" in schema else "")
        return "<integer" + bounds + "; emit a number, not a string>"
    if kind == "string":
        return "<your string value>"
    raise ValueError(f"Unsupported response template type: {kind!r}")


def _format_instruction(schema: dict[str, Any]) -> str:
    return ("\n\nOUTPUT FORMAT: Return exactly one JSON object containing your actual answer, "
            "not a schema or description of the format. Preserve the keys and nesting "
            "shown below. Replace every angle-bracket placeholder with your own value; "
            "never output placeholders. Fields marked integer must be JSON numbers, "
            "not quoted strings. For array fields use zero or more items as appropriate. "
            "Fields ending in _json contain JSON serialized as a string. "
            "Do not add markdown, extra keys, or a second object.\n"
            "Required response shape (placeholders only, not example answers):\n"
            + json.dumps(_format_template(schema), ensure_ascii=False, indent=2))


def _restore_work_note_envelope(payload: dict[str, Any], schema: dict[str, Any],
                                spec: ModelSpec, metadata: dict[str, Any]) -> dict[str, Any]:
    """Only wrap an otherwise exact, complete flat work note; no content repair."""
    import jsonschema
    if (spec.provider != "openrouter" or schema.get("type") != "object"
            or set(schema.get("properties", {})) != {"work_note"}
            or set(schema.get("required", [])) != {"work_note"}):
        return payload
    inner = schema["properties"]["work_note"]
    if (inner.get("type") != "object" or not inner.get("additionalProperties") is False
            or set(payload) != set(inner.get("required", []))
            or set(payload) != set(inner.get("properties", {}))):
        return payload
    try:
        jsonschema.validate(payload, inner)
        wrapped = {"work_note": payload}
        jsonschema.validate(wrapped, schema)
    except jsonschema.ValidationError:
        return payload
    metadata["output_envelope_normalization"] = "exact_flat_work_note_wrapped"
    return wrapped


def parse_completion(response: dict[str, Any], spec: ModelSpec,
                     output_schema: dict[str, Any], metadata: dict[str, Any] | None = None) -> Completion:
    """Pure parser: strict validation with a logged, lossless work-note envelope normalization."""
    import jsonschema
    metadata = dict(metadata or {})
    raw_text, summaries, traces, refusal = "", [], [], None
    state, error = "ok", None
    if response.get("error"):
        state, error = "provider_error", _json(response["error"])
    elif spec.provider == "openai":
        for item in response.get("output", []):
            if item.get("type") == "reasoning":
                summaries += [part.get("text", "") for part in item.get("summary", [])
                              if part.get("type") == "summary_text"]
            elif item.get("type") == "message":
                # A response can contain commentary; parse final output only.
                if item.get("phase") not in (None, "final_answer"):
                    continue
                for part in item.get("content", []):
                    if part.get("type") == "output_text":
                        raw_text += part.get("text", "")
                    elif part.get("type") == "refusal":
                        refusal = part.get("refusal", "refused")
        if response.get("status") == "incomplete":
            state, error = "truncated", _json(response.get("incomplete_details") or {})
        elif response.get("status") not in (None, "completed"):
            state, error = "provider_error", str(response.get("status"))
    else:
        choice = (response.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        raw_text = msg.get("content") or ""
        refusal = msg.get("refusal")
        reasoning = msg.get("reasoning")
        if not isinstance(reasoning, str) or not reasoning:
            # OpenRouter documents reasoning_content as an alias, and the
            # official Qwen serving examples expose either field.
            reasoning = msg.get("reasoning_content")
        has_aggregated_reasoning = isinstance(reasoning, str) and bool(reasoning)
        if has_aggregated_reasoning:
            traces.append(reasoning)
        for detail in msg.get("reasoning_details") or []:
            # Encrypted/opaque reasoning is deliberately not decoded or treated
            # as readable evidence. Summary/text have separate meanings.
            if detail.get("type") == "reasoning.summary":
                summaries.append(detail.get("summary", ""))
            elif detail.get("type") == "reasoning.text" and not has_aggregated_reasoning:
                traces.append(detail.get("text", ""))
        metadata["backend_provider"] = response.get("provider")
        metadata["system_fingerprint"] = response.get("system_fingerprint")
        metadata["finish_reason"] = choice.get("finish_reason")
        metadata["native_finish_reason"] = choice.get("native_finish_reason")
        if choice.get("finish_reason") == "length":
            state, error = "truncated", "Output and/or reasoning token cap reached."
        elif choice.get("finish_reason") in ("content_filter", "error"):
            state, error = "provider_error", str(choice.get("finish_reason"))
    if refusal:
        state, error = "refusal", str(refusal)
    payload = None
    if state == "ok":
        try:
            payload = json.loads(raw_text)
            if not isinstance(payload, dict):
                raise ValueError("Expected one JSON object.")
        except (ValueError, TypeError) as exc:
            state, error, payload = "invalid_json", str(exc), None
        if payload is not None:
            try:
                payload = _restore_work_note_envelope(payload, output_schema, spec, metadata)
                jsonschema.validate(payload, output_schema)
            except jsonschema.ValidationError as exc:
                state, error = "schema_error", exc.message
    usage = _usage(response, spec.provider)
    metadata["billing_status"] = "reported" if usage["usage_available"] else "unknown"
    return Completion(state, payload, raw_text, "\n".join(summaries), "\n".join(traces),
                      usage, _estimate_cost(spec, usage), response.get("id"),
                      response.get("model", spec.model), metadata, error)


class ProviderClient:
    def __init__(self, models: Mapping[str, ModelSpec | Mapping[str, Any]] | None = None,
                 api_keys: Mapping[str, str] | None = None, *, live_enabled: bool = False,
                 timeout_seconds: float = 180):
        self.models = {k: dataclasses.replace(v) if isinstance(v, ModelSpec) else ModelSpec(**v)
                       for k, v in (models or DEFAULT_MODELS).items()}
        self._api_keys = dict(api_keys or {})
        self.live_enabled = bool(live_enabled)
        self.timeout_seconds = timeout_seconds
        self.preflight_metadata: dict[str, dict[str, Any]] = {}

    def _key(self, spec: ModelSpec) -> str:
        key = self._api_keys.get(spec.provider)
        if not key:
            raise ValueError(f"A {spec.provider} API key was not supplied to ProviderClient.")
        return key

    @staticmethod
    def _base(spec: ModelSpec) -> str:
        base = spec.base_url or ("https://api.openai.com/v1" if spec.provider == "openai"
                                 else "https://openrouter.ai/api/v1")
        if not base.startswith("https://"):
            raise ValueError("Live provider URLs must use HTTPS.")
        return base.rstrip("/")

    async def preflight(self, model_alias: str) -> dict[str, Any]:
        """Read-only catalog/access check. Does not make a model inference request.

        No secret is included in returned metadata. A model ID is required to
        match exactly; no selection of a different model occurs automatically.
        The generation-format and reasoning check belongs to the paid smoke run.
        """
        import httpx
        spec = self.models[model_alias]
        headers = {"Authorization": "Bearer " + self._key(spec)}
        async with httpx.AsyncClient(timeout=self.timeout_seconds, follow_redirects=False) as client:
            if spec.provider == "openai":
                r = await client.get(self._base(spec) + "/models/" + spec.model, headers=headers)
                r.raise_for_status()
                data = r.json()
                if data.get("id") != spec.model:
                    raise ValueError("OpenAI catalog did not return the exact requested model ID.")
                result = {"model": data, "checked_at_unix": time.time(),
                          "inference_tested": False}
            elif spec.provider == "openrouter":
                if not spec.provider_slug:
                    raise ValueError("Pin provider_slug before preflight; auto routing is disabled.")
                r = await client.get(self._base(spec) + "/models/" + spec.model + "/endpoints",
                                     headers=headers)
                r.raise_for_status()
                data = r.json().get("data") or {}
                if data.get("id") not in (None, spec.model):
                    raise ValueError("OpenRouter catalog returned a different model ID.")
                endpoints = data.get("endpoints") or []
                exact = [ep for ep in endpoints if ep.get("tag") == spec.provider_slug]
                selected = exact or [ep for ep in endpoints if (
                    ep.get("provider_slug") == spec.provider_slug or
                    str(ep.get("provider_name", "")).lower().replace(" ", "") ==
                    spec.provider_slug.lower().replace(" ", ""))]
                if not selected:
                    raise ValueError(f"Pinned endpoint {spec.provider_slug!r} is unavailable for {spec.model}.")
                tags = {ep.get("tag") for ep in selected}
                if len(tags) != 1 or None in tags:
                    raise ValueError("Provider has several endpoints; set provider_slug to one exact tag from its catalog.")
                spec.provider_slug = next(iter(tags))
                supports = set().union(*(set(ep.get("supported_parameters") or []) for ep in selected))
                if supports and "response_format" not in supports:
                    raise ValueError("Pinned provider does not advertise structured output support.")
                # Prices are per token in the endpoint API. Never lower the
                # planning bounds; higher live prices increase the reservation.
                for ep in selected:
                    prices = ep.get("pricing") or {}
                    if prices.get("prompt") is not None:
                        spec.input_usd_per_million = max(spec.input_usd_per_million,
                                                        float(prices["prompt"]) * 1e6)
                    if prices.get("completion") is not None:
                        spec.output_usd_per_million = max(spec.output_usd_per_million,
                                                         float(prices["completion"]) * 1e6)
                result = {"model_id": spec.model, "provider_slug": spec.provider_slug,
                          "endpoints": selected, "checked_at_unix": time.time(),
                          "inference_tested": False}
            else:
                raise ValueError("Unsupported provider: " + spec.provider)
        self.preflight_metadata[model_alias] = result
        return result

    def request_body(self, role: str, model_alias: str, system_prompt: str,
                     user_payload: Any, output_schema: dict[str, Any],
                     max_output_tokens: int) -> dict[str, Any]:
        spec = self.models[model_alias]
        if type(max_output_tokens) is not int or max_output_tokens < 1:
            raise ValueError("max_output_tokens must be a positive integer")
        user_text = user_payload if isinstance(user_payload, str) else _json(user_payload)
        if spec.provider == "openai":
            body = {"model": spec.model, "store": False,
                    "input": [{"role": "system", "content": system_prompt},
                              {"role": "user", "content": user_text}],
                    "max_output_tokens": max_output_tokens,
                    "reasoning": {"effort": spec.reasoning_effort},
                    "text": {"format": {"type": "json_schema", "name": "tara_response",
                                         "strict": True, "schema": output_schema}}}
            if spec.reasoning_summary:
                body["reasoning"]["summary"] = "auto"
            return body
        if spec.provider != "openrouter" or not spec.provider_slug:
            raise ValueError("OpenRouter requires an explicitly pinned provider_slug.")
        # JSON-object transport avoids the observed strict-schema whitespace loop.
        # Show only a shape template to avoid schema echo; validate locally.
        format_instruction = _format_instruction(output_schema)
        return {"model": spec.model,
                "messages": [{"role": "system", "content": system_prompt + format_instruction},
                             {"role": "user", "content": user_text}],
                "max_tokens": max_output_tokens, "stream": False,
                "reasoning": {"effort": spec.reasoning_effort, "exclude": False},
                "provider": {"only": [spec.provider_slug], "order": [spec.provider_slug],
                             "allow_fallbacks": False,
                             "require_parameters": True},
                "response_format": {"type": "json_object"}}

    def maximum_cost_estimate(self, role: str, model_alias: str, system_prompt: str,
                              user_payload: Any, output_schema: dict[str, Any],
                              max_output_tokens: int) -> float:
        """Conservative byte-count reservation, not a tokenizer-exact bill.

        Input UTF-8 bytes plus 1024 overhead is a deliberately loose upper bound
        for these short text/JSON requests. All reasoning is inside the output
        cap for the selected providers. No caching discount is assumed.
        """
        spec = self.models[model_alias]
        spec.__post_init__()
        body = self.request_body(role, model_alias, system_prompt, user_payload,
                                 output_schema, max_output_tokens)
        input_bound = len(_json(body).encode("utf-8")) + 1024
        input_rate = max(spec.input_usd_per_million, spec.cached_input_usd_per_million or 0)
        return (input_bound * input_rate +
                max_output_tokens * spec.output_usd_per_million) / 1e6

    async def complete(self, role: str, model_alias: str, system_prompt: str,
                       user_payload: Any, output_schema: dict[str, Any],
                       max_output_tokens: int) -> Completion:
        import httpx
        if not self.live_enabled:
            raise RuntimeError("Live inference is disabled. Use a mock client or explicitly enable the live run.")
        spec = self.models[model_alias]
        if model_alias not in self.preflight_metadata:
            raise RuntimeError("Run catalog preflight before inference for " + model_alias)
        body = self.request_body(role, model_alias, system_prompt, user_payload,
                                 output_schema, max_output_tokens)
        endpoint = "/responses" if spec.provider == "openai" else "/chat/completions"
        metadata = {"role": role, "alias": model_alias, "requested_model": spec.model,
                    "provider": spec.provider, "provider_slug": spec.provider_slug,
                    "request_sha256": hashlib.sha256(_json(body).encode()).hexdigest(),
                    "request_body": body, "started_at_unix": time.time(),
                    "max_output_tokens": max_output_tokens,
                    "native_reasoning_requested": True,
                    "model_spec": dataclasses.asdict(spec)}
        try:
            # httpx default transport has no automatic retry. Redirects are
            # disabled so credentials never follow a redirected provider URL.
            async with httpx.AsyncClient(timeout=self.timeout_seconds,
                                         follow_redirects=False) as client:
                response = await client.post(self._base(spec) + endpoint,
                    headers={"Authorization": "Bearer " + self._key(spec),
                             "Content-Type": "application/json"}, json=body)
            metadata["elapsed_seconds"] = time.time() - metadata["started_at_unix"]
            metadata["http_status"] = response.status_code
            metadata["http_request_id"] = response.headers.get("x-request-id")
            if response.status_code >= 500:
                raise ProviderCallError(f"Provider HTTP {response.status_code}; no automatic retry.",
                                        possibly_billed=True, request_metadata=metadata)
            if response.status_code >= 400 or 300 <= response.status_code < 400:
                # Do not echo provider response bodies, which can contain input.
                raise ProviderCallError(f"Provider HTTP {response.status_code}; see provider dashboard.",
                                        possibly_billed=False, request_metadata=metadata)
            data = response.json()
        except ProviderCallError:
            raise
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderCallError(f"Provider request outcome uncertain ({type(exc).__name__}); no retry.",
                                    possibly_billed=True, request_metadata=metadata) from exc
        result = parse_completion(data, spec, output_schema, metadata)
        if result.model_id != spec.model:
            # Some providers return canonical backend IDs. Record rather than
            # silently claiming the requested snapshot was the returned one.
            result.request_metadata["returned_model_differs"] = True
        return result
