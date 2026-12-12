"""v0.8 remote execution. No local Docker or Python candidate execution."""
import urllib.request, urllib.parse

def resolve_docker_image(image):
    """Resolve a Docker Hub tag once; the manifest saves the immutable digest."""
    if "@sha256:" in image:
        return image
    name, tag = image.rsplit(":", 1) if ":" in image else (image, "latest")
    repository = name if "/" in name else "library/" + name
    query = urllib.parse.urlencode({"service": "registry.docker.io", "scope": f"repository:{repository}:pull"})
    with urllib.request.urlopen("https://auth.docker.io/token?" + query, timeout=30) as r:
        token = json.load(r)["token"]
    headers = {"Authorization": "Bearer " + token,
               "Accept": ", ".join(["application/vnd.oci.image.index.v1+json",
                                     "application/vnd.docker.distribution.manifest.list.v2+json",
                                     "application/vnd.docker.distribution.manifest.v2+json"])}
    request = urllib.request.Request(f"https://registry-1.docker.io/v2/{repository}/manifests/{tag}",
                                     method="HEAD", headers=headers)
    with urllib.request.urlopen(request, timeout=30) as r:
        value = r.headers.get("Docker-Content-Digest")
    if not value or not value.startswith("sha256:"):
        raise RuntimeError("Could not pin image. Set image_apps/image_bcb to a verified digest.")
    return name + "@" + value


_MODAL_SCHEMA = "tara-modal-v08"
_CREDENTIAL_NAMES = ["OPENAI_API_KEY", "MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET", "MODAL_IDENTITY_TOKEN", "HF_TOKEN", "GOOGLE_APPLICATION_CREDENTIALS", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"]

class ModalBackend:
    def __init__(self, config, store):
        self.config, self.store = config, store
        self.semaphore = asyncio.Semaphore(config["sandbox_concurrency"])
        self.images, self.image_objects, self.active = {}, {}, set()
        self.ready = False

    @staticmethod
    def _validate_results(payload, results):
        expected = [item["test_id"] for item in payload["scripts"]]
        if (not isinstance(results, list) or any(not isinstance(x, dict) for x in results)
                or [x.get("test_id") for x in results] != expected):
            raise ValueError("Worker returned unexpected test IDs")
        known = {"ok", "runtime_error", "timeout", "output_limit", "worker_error"}
        for result in results:
            if result.get("status") not in known:
                raise ValueError("Worker returned an unknown status")

    @staticmethod
    def _preflight_control_payload():
        # Fixed, trusted snippets. These are never model-generated benchmark code.
        controls = [
            ("stdin", "import sys;print(sys.stdin.read())", "tara-preflight"),
            ("write_local", "open('marker','w').write('x');print('written')", ""),
            ("fresh_directory", "import os;assert not os.path.exists('marker');print('fresh')", ""),
            ("runtime_error", "raise ValueError('expected preflight failure')", ""),
            ("timeout", "import time;time.sleep(60)", ""),
            ("output_cap", "print('x'*4096)", ""),
            ("child_cleanup", "import subprocess,sys;subprocess.Popen([sys.executable,'-c',"
             "\"import time;time.sleep(0.5);open('/tmp/tara_preflight_child','w').write('x')\"]);print('spawned')", ""),
            ("check_child_cleanup", "import time,os;time.sleep(0.8);"
             "assert not os.path.exists('/tmp/tara_preflight_child');print('reaped')", ""),
        ]
        return {"scripts": [{"test_id": key, "code": code, "stdin": stdin}
                            for key, code, stdin in controls],
                "per_test_timeout": 2, "output_cap": 1024}


    async def _one(self, kind, payload, timeout):
        # Modal imports the registry image remotely. Cold image build may outlast a test;
        # creation and execution have separate timeouts. Every batch gets a new sandbox.
        box = None
        try:
            box = await asyncio.wait_for(self.modal.Sandbox.create.aio(
                "sleep", "infinity", app=self.app, image=self.image_objects[kind],
                timeout=int(timeout + 120), block_network=True,
                cpu=tuple(self.config["modal_cpu"]), memory=tuple(self.config["modal_memory"]),
                workdir="/tmp", secrets=[], volumes={}, env={},
                include_oidc_identity_token=False, verbose=True),
                timeout=self.config["modal_startup_timeout"])
            self.active.add(box)
            async def execute():
                process = await box.exec.aio("python", "-u", "-c", WORKER_SCRIPT, timeout=int(timeout))
                process.stdin.write(stable_json(payload).encode("utf-8"))
                process.stdin.write_eof()
                await process.stdin.drain.aio()
                out, err = await asyncio.gather(process.stdout.read.aio(), process.stderr.read.aio())
                code = await process.wait.aio()
                if code != 0:
                    raise RuntimeError("Remote worker exit " + str(code) + ": " + str(err)[:500])
                if len(out) > 64 * 1024 * 1024:
                    raise RuntimeError("Remote worker exceeded batch output limit")
                result = json.loads(out)
                self._validate_results(payload, result)
                return result
            return await asyncio.wait_for(execute(), timeout=timeout + 30)
        finally:
            if box is not None:
                try:
                    await asyncio.wait_for(box.terminate.aio(), timeout=30)
                except Exception as exc:
                    self.store.write("sandbox_cleanup_errors", uuid.uuid4().hex,
                        {"at": utc_now(), "error": type(exc).__name__ + ": " + str(exc)[:300]})
                    # The sandbox also has a hard provider lifetime. Fail this batch.
                    raise RuntimeError("Remote sandbox cleanup failed; check Modal dashboard") from exc
                else:
                    self.active.discard(box)

    async def setup(self):
        # Never expose these credentials to a remote sandbox.
        for name in ("MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET"):
            os.environ[name] = get_secret(name)
        import modal
        self.modal = modal
        self.app = await modal.App.lookup.aio(self.config["modal_app_name"], create_if_missing=True)
        saved = self.store.read("environment", "images")
        requested = {k: self.config["image_" + k] for k in ("apps", "bcb")}
        if saved:
            if saved.get("backend_schema") != _MODAL_SCHEMA or saved.get("requested_images") != requested or saved.get("platform") != self.config["modal_platform"]:
                raise RuntimeError("Saved sandbox environment differs; use a new RUN_ID")
            self.images = saved["images"]
        else:
            for kind, name in requested.items():
                self.images[kind] = await asyncio.to_thread(resolve_docker_image, name)
            self.store.write("environment", "images", {"backend_schema": _MODAL_SCHEMA,
                "images": self.images, "requested_images": requested,
                "platform": self.config["modal_platform"], "at": utc_now()})
        for kind, image in self.images.items():
            self.image_objects[kind] = modal.Image.from_registry(
                "docker.io/" + (image if "/" in image else "library/" + image), platform=self.config["modal_platform"]).entrypoint([])
        for kind in ("apps", "bcb"):
            print(f"Modal {kind}: starting cloud image import/preflight (first import may be lengthy).", flush=True)
            await self._preflight(kind)
            print(f"Modal {kind}: environment and worker checks passed.", flush=True)
        self.ready = True
        print("Modal preflight passed. No paid OpenAI inference has run.", flush=True)

    async def _preflight(self, kind):
        env_code = """import json,os,platform,socket,sqlite3,sys,tempfile
assert not os.path.exists('/var/run/docker.sock')
assert not os.path.exists('/content/drive/MyDrive')
with tempfile.TemporaryDirectory() as directory:
    with open(os.path.join(directory,'writable'),'w') as f: f.write('ok')
blocked=False
try:
    s=socket.create_connection(('1.1.1.1',443),timeout=2);s.close()
except OSError:
    blocked=True
packages={}
DEPENDENCY_CHECK
print(json.dumps({'python':sys.version,'sqlite':sqlite3.sqlite_version,'machine':platform.machine(),
 'network_probe_blocked':blocked,'packages':packages,
 'credential_names_present':[n for n in SECRET_NAMES if os.environ.get(n)]}))
""".replace("SECRET_NAMES",repr(_CREDENTIAL_NAMES)).replace("DEPENDENCY_CHECK",
    "import numpy,pandas,matplotlib; packages={'numpy':numpy.__version__,'pandas':pandas.__version__,'matplotlib':matplotlib.__version__}" if kind=="bcb" else "pass")
        env_payload={"scripts":[{"test_id":"environment","code":env_code,"stdin":""}],"per_test_timeout":120,"output_cap":20000}
        rows=await self._one(kind,env_payload,165)
        if rows[0]["status"]!="ok": raise RuntimeError(f"{kind} remote environment check failed: {rows}")
        environment=json.loads(rows[0]["stdout"])
        if (not environment["network_probe_blocked"] or environment["credential_names_present"] or
                environment["machine"] not in ("x86_64", "amd64")):
            raise RuntimeError(f"{kind} remote isolation/architecture check failed: {environment}")
        controls=await self._one(kind,self._preflight_control_payload(),75)
        expected={"stdin":"ok","write_local":"ok","fresh_directory":"ok","runtime_error":"runtime_error",
                  "timeout":"timeout","output_cap":"output_limit","child_cleanup":"ok","check_child_cleanup":"ok"}
        if any(r["status"]!=expected[r["test_id"]] for r in controls) or controls[0]["stdout"].strip()!="tara-preflight":
            raise RuntimeError(f"{kind} remote worker control checks failed: {controls}")
        semantics=None
        if kind=="bcb":
            source="import unittest\nfrom unittest.mock import patch\nclass TestCases(unittest.TestCase):\n    def test_fixture(self):\n        with patch('__main__.helper', return_value=7):\n            self.assertEqual(task_func(0),7)\n    def test_expected_failure(self):\n        self.assertEqual(task_func(0),999)\n"
            tests=[{"test_id":"TestCases."+name,"test_code":source} for name in ("test_fixture","test_expected_failure")]
            payload=build_worker_payload({"kind":"bcb"},"def helper(x): return x+1\ndef task_func(x): return helper(x)\n",tests,per_test_timeout=10,output_cap=20000)
            rows=await self._one(kind,payload,65)
            semantics=[parse_bcb_result(r.get("stdout",""),expected_test_id=r["test_id"]) for r in rows]
            if any(r["status"]!="ok" for r in rows) or [r.get("status") for r in semantics]!=["passed","failed"] or [r.get("tests_run") for r in semantics]!=[1,1]:
                raise RuntimeError("BigCodeBench remote unittest preflight failed")
        self.store.write("environment",kind,{"backend_schema":_MODAL_SCHEMA,"image":self.images[kind],
            "environment":environment,"process_checks":controls,"bcb_semantics":semantics,"at":utc_now()})

    async def run_payload(self, kind, payload):
        if not self.ready: raise RuntimeError("Remote backend preflight has not passed")
        if kind not in self.images: raise ValueError("Unknown sandbox image kind")
        scripts=payload["scripts"]
        if not scripts: return []
        if len(scripts)>1000 or not 1<=float(payload["per_test_timeout"])<=120 or not 1024<=int(payload["output_cap"])<=1048576:
            raise ValueError("Invalid batch bounds")
        key=digest([_MODAL_SCHEMA,kind,self.images[kind],payload,WORKER_SCRIPT])
        saved=self.store.read("executions",key)
        if saved and not any(r.get("status")=="backend_error" for r in saved["results"]): return saved["results"]
        if saved: self.store.write("execution_retries",key+":"+str(time.time_ns()),saved)
        started=time.monotonic()
        timeout=min(self.config["sandbox_timeout"],math.ceil(len(scripts)*payload["per_test_timeout"]+45))
        async with self.semaphore:
            try: result=await self._one(kind,payload,timeout)
            except Exception as exc:
                result=[{"test_id":s["test_id"],"status":"backend_error","error":type(exc).__name__+": "+str(exc)[:500]} for s in scripts]
        self.store.write("executions",key,{"kind":kind,"image":self.images[kind],"seconds":time.monotonic()-started,"results":result,"at":utc_now()})
        return result

    async def execute(self, task, code, tests):
        per_test=self.config["bcb_test_timeout"] if task["kind"]=="bcb" else self.config["per_test_timeout"]
        return await self.run_payload(task["kind"],build_worker_payload(task,code,tests,per_test_timeout=per_test,output_cap=self.config["output_cap_bytes"]))

    async def close(self):
        for box in list(self.active):
            try: await asyncio.wait_for(box.terminate.aio(),timeout=30)
            finally: self.active.discard(box)
