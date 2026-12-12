"""Disposable, network-blocked Modal execution for model-produced solve functions.

There is deliberately no local execution fallback. No credential, reference
implementation, expected result, or benchmark module is copied into a sandbox.
The external controller compares outputs with its trusted oracle. A sandbox
status is an execution observation, never a declaration of test correctness.

The syntax gate narrows the benchmark language; it is NOT the security boundary.
Modal isolation, blocked networking, no mounts/secrets, per-case processes and
resource limits provide the operational boundary. No live sandbox is launched at
import time. The Colab preflight must run the canonical references remotely.
"""
from __future__ import annotations

import ast
import asyncio
import hashlib
import importlib.metadata
import json
import math
from typing import Any


ALLOWED_MODULES = frozenset({"math", "collections", "itertools", "functools", "heapq",
    "bisect", "statistics", "decimal", "fractions", "re", "string", "datetime",
    "calendar", "operator", "copy", "json"})
FORBIDDEN_NAMES = frozenset({"eval", "exec", "compile", "open", "input", "breakpoint",
    "globals", "locals", "vars", "getattr", "setattr", "delattr", "dir", "help",
    "exit", "quit", "memoryview"})
MAX_CODE_BYTES = 30000
MAX_INPUT_BYTES = 20000
MAX_CASES = 300


def validate_source(code: str) -> list[str]:
    """Parse only, never execute. Same language restrictions apply to every arm."""
    if not isinstance(code, str) or len(code.encode("utf-8")) > MAX_CODE_BYTES:
        return ["Source must be a string of at most 30000 UTF-8 bytes."]
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"SyntaxError at line {exc.lineno}: {exc.msg}"]
    errors = []
    if not any(isinstance(n, ast.FunctionDef) and n.name == "solve" for n in tree.body):
        errors.append("A top-level def solve(payload) is required.")
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            modules = ([a.name for a in node.names] if isinstance(node, ast.Import)
                       else [node.module or ""])
            if any(m.split(".")[0] not in ALLOWED_MODULES for m in modules):
                errors.append("Only the documented algorithmic stdlib imports are allowed.")
            if isinstance(node, ast.ImportFrom) and (node.level or any(a.name == "*" for a in node.names)):
                errors.append("Relative and wildcard imports are not allowed.")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            errors.append("Private/dunder attribute access is outside the benchmark language.")
        if isinstance(node, ast.Name) and (node.id in FORBIDDEN_NAMES or node.id.startswith("__")):
            errors.append("Reflection, file/process access and dynamic code evaluation are not allowed.")
        if isinstance(node, (ast.ClassDef, ast.AsyncFunctionDef, ast.Await, ast.Yield, ast.YieldFrom)):
            errors.append("Use synchronous functions, without classes or generators.")
    return sorted(set(errors))


# This is trusted harness source sent into a disposable sandbox. Candidate code
# runs in its own resource-limited child, not in the controller process.
_CHILD = r'''
import builtins, contextlib, json, sys
packet = json.loads(sys.stdin.buffer.read())
allowed = set(packet["allowed_modules"])
original_import = builtins.__import__
def safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name.split(".")[0] not in allowed:
        raise ImportError("Module outside benchmark language")
    return original_import(name, globals, locals, fromlist, level)
class BoundedLog:
    def __init__(self, cap):
        self.cap = cap
        self.size = 0
        self.parts = []
    def write(self, text):
        text = str(text)
        self.size += len(text.encode("utf-8"))
        if self.size > self.cap:
            raise RuntimeError("Diagnostic output limit exceeded")
        self.parts.append(text)
        return len(text)
    def flush(self):
        return None
deny = set(packet["forbidden_names"]) | {"__import__", "__loader__", "__spec__"}
safe = {k: v for k, v in vars(builtins).items() if k not in deny and not k.startswith("__")}
safe["__import__"] = safe_import
scope = {"__builtins__": safe, "__name__": "candidate"}
log = BoundedLog(2048)
try:
    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        exec(compile(packet["code"], "<candidate>", "exec"), scope, scope)
        value = scope["solve"](packet["input"])
    encoded = json.dumps({"status": "ok", "output": value,
                          "diagnostic": "".join(log.parts)}, allow_nan=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > packet["max_output_bytes"]:
        encoded = json.dumps({"status": "output_limit", "output": None,
                              "error": "Returned JSON exceeds output budget."})
except BaseException as exc:
    encoded = json.dumps({"status": "error", "output": None,
                          "error": type(exc).__name__ + ": " + str(exc)[:500]})
sys.stdout.write(encoded)
'''


_SUPERVISOR = r'''
import json, math, os, resource, selectors, signal, subprocess, sys, tempfile, time
CHILD = __CHILD_LITERAL__
packet = json.loads(sys.stdin.buffer.read())
limit = packet["case_timeout_seconds"]
cap = packet["max_output_bytes"]
def restrict():
    os.setsid()
    resource.setrlimit(resource.RLIMIT_CPU, (max(1, math.ceil(limit)), max(2, math.ceil(limit)+1)))
    resource.setrlimit(resource.RLIMIT_AS, (256*1024*1024, 256*1024*1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (65536, 65536))
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if os.geteuid() == 0:
        os.setgroups([])
        os.setgid(65534)
        os.setuid(65534)
    resource.setrlimit(resource.RLIMIT_NPROC, (8, 8))
def terminate(p):
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    p.wait()
results = []
for inp in packet["inputs"]:
    began = time.monotonic()
    child_packet = {k:v for k,v in packet.items() if k not in ("inputs", "case_timeout_seconds")}
    child_packet["input"] = inp
    with tempfile.TemporaryDirectory(prefix="case-") as directory:
        os.chmod(directory, 0o777)
        p = subprocess.Popen([sys.executable, "-I", "-c", CHILD],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=directory, env={"PATH": "/usr/local/bin:/usr/bin:/bin", "PYTHONHASHSEED": "0",
                                "LANG": "C.UTF-8"}, preexec_fn=restrict)
        raw_packet = json.dumps(child_packet, allow_nan=False).encode()
        p.stdin.write(raw_packet)
        p.stdin.close()
        streams = selectors.DefaultSelector()
        streams.register(p.stdout, selectors.EVENT_READ, "out")
        streams.register(p.stderr, selectors.EVENT_READ, "err")
        buffers = {"out": bytearray(), "err": bytearray()}
        failure = None
        while streams.get_map():
            remaining = limit - (time.monotonic() - began)
            if remaining <= 0:
                failure = "timeout"
                terminate(p)
                break
            for key, event in streams.select(min(remaining, 0.05)):
                chunk = os.read(key.fileobj.fileno(), 4096)
                if not chunk:
                    streams.unregister(key.fileobj)
                    continue
                buffers[key.data].extend(chunk)
                if sum(len(v) for v in buffers.values()) > cap:
                    failure = "output_limit"
                    terminate(p)
                    break
            if failure:
                break
        streams.close()
        if failure:
            result = {"status": failure, "output": None, "error": failure}
        else:
            remaining = max(0.01, limit-(time.monotonic()-began))
            try:
                p.wait(timeout=remaining)
                if p.returncode != 0:
                    result = {"status": "error", "output": None,
                              "error": "Candidate process exited " + str(p.returncode)}
                else:
                    result = json.loads(buffers["out"].decode("utf-8"))
                    if not isinstance(result, dict) or result.get("status") not in ("ok", "error", "output_limit"):
                        raise ValueError("Invalid child result")
            except subprocess.TimeoutExpired:
                terminate(p)
                result = {"status": "timeout", "output": None, "error": "Case deadline reached"}
            except (ValueError, UnicodeError):
                result = {"status": "error", "output": None, "error": "Invalid candidate output framing"}
        result["elapsed_seconds"] = round(time.monotonic()-began, 6)
        results.append(result)
        p.stdout.close()
        p.stderr.close()
print(json.dumps({"results": results, "python_version": sys.version}, allow_nan=False, separators=(",", ":")))
'''.replace("__CHILD_LITERAL__", repr(_CHILD))


class ModalRunner:
    def __init__(self, app_name: str = "tara-worklogs-duel", *, live_enabled: bool = False,
                 case_timeout_seconds: float = 3, max_output_bytes: int = 16000,
                 pinned_image_id: str | None = None):
        if not 0 < case_timeout_seconds <= 30:
            raise ValueError("Per-case timeout must be in (0, 30] seconds.")
        if not 1024 <= max_output_bytes <= 65536:
            raise ValueError("Output cap must be between 1024 and 65536 bytes.")
        if pinned_image_id is not None and (not isinstance(pinned_image_id, str)
                or not pinned_image_id.startswith("im-") or len(pinned_image_id) <= 3
                or pinned_image_id.strip() != pinned_image_id):
            raise ValueError("pinned_image_id must be a saved Modal image ID beginning im-.")
        self.app_name = app_name
        self.live_enabled = bool(live_enabled)
        self.case_timeout_seconds = float(case_timeout_seconds)
        self.max_output_bytes = int(max_output_bytes)
        self.pinned_image_id = pinned_image_id
        self.last_metadata: dict[str, Any] = {}
        self.execution_records: list[dict[str, Any]] = []
        self._image = None

    def _image_handle(self, modal_module):
        """Reuse exactly the saved image on resume; never substitute a rebuild."""
        if self._image is None:
            self._image = (modal_module.Image.from_id(self.pinned_image_id)
                           if self.pinned_image_id is not None else
                           modal_module.Image.debian_slim(python_version="3.12"))
        if self.pinned_image_id is not None and self._image.object_id != self.pinned_image_id:
            raise RuntimeError("Modal returned an image different from the pinned ID; no fallback allowed.")
        return self._image

    async def run(self, code: str, inputs: list[Any]) -> list[dict[str, Any]]:
        if not self.live_enabled:
            raise RuntimeError("Live Modal execution is disabled; no local fallback exists.")
        if not isinstance(inputs, list) or not 1 <= len(inputs) <= MAX_CASES:
            raise ValueError(f"Supply 1..{MAX_CASES} JSON inputs per sandbox batch.")
        for inp in inputs:
            if len(json.dumps(inp, allow_nan=False).encode()) > MAX_INPUT_BYTES:
                raise ValueError("One case exceeds the 20000-byte input cap.")
        errors = validate_source(code)
        if errors:
            self.last_metadata = {"status": "source_rejected", "sandbox_started": False,
                                  "cases": len(inputs),
                                  "source_sha256": hashlib.sha256(code.encode()).hexdigest(),
                                  "errors": errors}
            self.execution_records.append(self.last_metadata.copy())
            return [{"status": "rejected", "output": None,
                     "error": " ".join(errors), "elapsed_seconds": 0.0} for _ in inputs]
        return await asyncio.to_thread(self._run_sync, code, inputs)

    def _run_sync(self, code: str, inputs: list[Any]) -> list[dict[str, Any]]:
        try:
            import modal
        except ImportError as exc:
            raise RuntimeError("Install the notebook's Modal dependency before live execution.") from exc
        packet = {"code": code, "inputs": inputs, "allowed_modules": sorted(ALLOWED_MODULES),
                  "forbidden_names": sorted(FORBIDDEN_NAMES),
                  "case_timeout_seconds": self.case_timeout_seconds,
                  "max_output_bytes": self.max_output_bytes}
        app = modal.App.lookup(self.app_name, create_if_missing=True)
        image = self._image_handle(modal)
        lifetime = max(60, math.ceil(len(inputs)*self.case_timeout_seconds)+30)
        sandbox = None
        record = {"source_sha256": hashlib.sha256(code.encode()).hexdigest(),
                  "cases": len(inputs), "block_network": True, "secrets": False,
                  "mounts": False, "cpu_limit": 1, "memory_limit_mib": 512,
                  "case_timeout_seconds": self.case_timeout_seconds,
                  "sandbox_lifetime_seconds": lifetime,
                  "modal_version": importlib.metadata.version("modal"),
                  "requested_image_id": self.pinned_image_id,
                  "supervisor_sha256": hashlib.sha256(_SUPERVISOR.encode()).hexdigest()}
        try:
            sandbox = modal.Sandbox.create("python", "-I", "-c", _SUPERVISOR,
                app=app, image=image, timeout=lifetime, block_network=True,
                cpu=(1.0, 1.0), memory=(256, 512), secrets=[], volumes={},
                include_oidc_identity_token=False)
            record["sandbox_id"] = sandbox.object_id
            record["image_id"] = image.object_id
            sandbox.stdin.write(json.dumps(packet, allow_nan=False).encode())
            sandbox.stdin.write_eof()
            sandbox.stdin.drain()
            output = sandbox.stdout.read()
            stderr = sandbox.stderr.read()
            sandbox.wait()
            if sandbox.returncode != 0:
                raise RuntimeError(f"Sandbox supervisor failed (exit {sandbox.returncode}); no local fallback.")
            # The trusted supervisor already bounded every candidate output.
            if len(output.encode()) > len(inputs)*(self.max_output_bytes+1024)+4096:
                raise RuntimeError("Sandbox batch output exceeds its allowed bound.")
            data = json.loads(output)
            record["python_version"] = data.get("python_version")
            results = data.get("results")
            if not isinstance(results, list) or len(results) != len(inputs):
                raise RuntimeError("Sandbox did not return exactly one observation per input.")
            for result in results:
                if not isinstance(result, dict) or result.get("status") not in (
                    "ok", "error", "timeout", "output_limit"):
                    raise RuntimeError("Malformed execution observation from sandbox.")
                result["sandbox_id"] = sandbox.object_id
            record["status"] = "completed"
            record["execution_seconds"] = sum(r.get("elapsed_seconds", 0) for r in results)
            return results
        except Exception as exc:
            record["status"] = "infrastructure_error"
            record["error_type"] = type(exc).__name__
            raise
        finally:
            if sandbox is not None:
                try:
                    sandbox.terminate()
                except Exception as exc:
                    # The sandbox still has its hard lifetime. Preserve the
                    # cleanup uncertainty in the ledger without losing outputs.
                    record["termination_error_type"] = type(exc).__name__
            self.last_metadata = record
            self.execution_records.append(record)
