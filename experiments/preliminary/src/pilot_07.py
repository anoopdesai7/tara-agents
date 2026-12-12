def stable_json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)

def digest(value):
    return hashlib.sha256(stable_json(value).encode()).hexdigest()

def utc_now():
    return datetime.now(timezone.utc).isoformat()

_SECRET_CACHE = {}

def get_secret(name, required=True):
    value = os.environ.get(name)
    if not value:
        try:
            value = userdata.get(name)
        except Exception:
            pass
    if not value:
        value = _SECRET_CACHE.get(name)
    if required and not value:
        raise RuntimeError(f"Missing {name}. Add it in Colab Secrets and enable notebook access, then Run all.")
    return value

class RecordStore:
    """Atomic local records plus optional compact, versioned backup snapshots.

    Completed request objects are the resume unit. An interrupted, ambiguous API
    request is never silently replayed. Only one notebook process may own a run.
    """
    def __init__(self, root, config, backup_dir=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.backup_dir = Path(backup_dir) if backup_dir else None
        self.config = copy.deepcopy(config)
        # A budget increase is operational, not an experimental change.
        design = {k: v for k, v in config.items() if k not in {"hard_budget_usd", "checkpoint_seconds"}}
        self.config_hash = digest(design)
        self.last_checkpoint = 0.0
        if self.backup_dir:
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            pointer = self.backup_dir / "LATEST.json"
            if not (self.root / "manifest.json").exists() and pointer.exists():
                info = json.loads(pointer.read_text(encoding="utf-8"))
                archive = self.backup_dir / info["file"]
                if hashlib.sha256(archive.read_bytes()).hexdigest() != info["sha256"]:
                    raise RuntimeError("Checkpoint checksum mismatch; inspect older snapshot.")
                with zipfile.ZipFile(archive) as z:
                    for name in z.namelist():
                        resolved = (self.root / name).resolve()
                        if self.root.resolve() not in resolved.parents:
                            raise RuntimeError("Unsafe checkpoint path")
                    z.extractall(self.root)
        path = self.root / "manifest.json"
        if path.exists():
            old = json.loads(path.read_text(encoding="utf-8"))
            if old["config_hash"] != self.config_hash:
                raise RuntimeError("This RUN_ID has a different design. Choose a new RUN_ID.")
        else:
            self._atomic(path, {"created_at": utc_now(), "config_hash": self.config_hash,
                               "config": config, "empirical": config["mode"] == "live"})
        # Requests and reservations get a write-ahead journal in the backup as well as
        # the local cache. This prevents a stale periodic snapshot from silently
        # repeating a completed or possibly billed generation after VM loss.
        self.wal = self.backup_dir / "api_journal.jsonl" if self.backup_dir else None
        if self.wal and self.wal.exists():
            for number, line in enumerate(self.wal.read_text(encoding="utf-8").splitlines(), 1):
                try:
                    event = json.loads(line)
                except ValueError as exc:
                    raise RuntimeError(f"Incomplete API journal at line {number}; inspect before resuming.") from exc
                if event["config_hash"] != self.config_hash:
                    raise RuntimeError("API journal belongs to a different design")
                self._atomic(self._path(event["kind"], event["key"]), event["value"])
        self._lock_path = self.root / "RUNNING.lock"
        self._lock_file = None

    def acquire(self):
        # OS lock is released on kernel death; no stale-file deletion needed.
        self._lock_file = self._lock_path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self._lock_file.seek(0, os.SEEK_END)
                if self._lock_file.tell() == 0:
                    self._lock_file.write(b"0")
                    self._lock_file.flush()
                self._lock_file.seek(0)
                msvcrt.locking(self._lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self._lock_file.close()
            self._lock_file = None
            raise RuntimeError("Cannot lock this RUN_ID; another process may be running it.") from exc

    def release(self):
        if self._lock_file:
            self._lock_file.close()
            self._lock_file = None

    @staticmethod
    def _atomic(path, value):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex)
        with tmp.open("w", encoding="utf-8") as f:
            f.write(stable_json(value)); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)

    def _path(self, kind, key):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", kind):
            raise ValueError("Invalid record kind")
        return self.root / kind / (digest(str(key)) + ".json")

    def read(self, kind, key):
        path = self._path(kind, key)
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def write(self, kind, key, value):
        if self.wal and kind.startswith("api_"):
            event = {"config_hash": self.config_hash, "kind": kind, "key": key, "value": value}
            with self.wal.open("a", encoding="utf-8") as f:
                f.write(stable_json(event) + "\n"); f.flush(); os.fsync(f.fileno())
        self._atomic(self._path(kind, key), value)

    def list(self, kind):
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((self.root / kind).glob("*.json"))]

    def checkpoint(self, force=False):
        if not self.backup_dir:
            return
        if not force and time.monotonic() - self.last_checkpoint < self.config["checkpoint_seconds"]:
            return
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
        local_zip = self.root.parent / ("snapshot-" + stamp + ".zip")
        with zipfile.ZipFile(local_zip, "w", zipfile.ZIP_DEFLATED) as z:
            for p in self.root.rglob("*"):
                if p.is_file() and ".tmp-" not in p.name and p.name != "RUNNING.lock":
                    z.write(p, p.relative_to(self.root))
        sha = hashlib.sha256(local_zip.read_bytes()).hexdigest()
        destination = self.backup_dir / local_zip.name
        shutil.copyfile(local_zip, destination)
        if hashlib.sha256(destination.read_bytes()).hexdigest() != sha:
            raise IOError("Backup checkpoint verification failed")
        self._atomic(self.backup_dir / "LATEST.json", {"file": destination.name, "sha256": sha, "at": utc_now()})
        # Retain previous complete snapshot if a future backup write is interrupted.
        older = sorted(self.backup_dir.glob("snapshot-*.zip"), key=lambda p: p.name)
        for p in older[:-2]:
            p.unlink()
        local_zip.unlink(missing_ok=True)
        self.last_checkpoint = time.monotonic()

def open_store():
    root = Path(RESULTS_DIRECTORY).expanduser().resolve() / MODE / RUN_ID
    backup = Path(BACKUP_DIRECTORY).expanduser().resolve() / MODE / RUN_ID if BACKUP_DIRECTORY else None
    if backup and (backup == root or root in backup.parents or backup in root.parents):
        raise ValueError("Results and backup directories must be separate, non-nested folders.")
    return RecordStore(root, CONFIG, backup)
