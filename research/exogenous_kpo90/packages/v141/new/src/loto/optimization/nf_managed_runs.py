"""Local, explicitly device-controlled managed Direct Hit runs; no LLM or production database."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import re
import signal
import sqlite3
import stat
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from loto.evaluation.prediction_seal import canonical_json_bytes, sha256_file, utc_now
from loto.evaluation.raw_baselines import geometry_for_logical_game
from loto.optimization.nf_managed_audit import audit_evaluation

TERMINAL = ("SUCCEEDED", "FAILED", "TIMEOUT", "CANCELLED", "BLOCKED")
MAX_INPUT = 16 * 1024 * 1024
DEFAULT_LOCK = Path("/mnt/e/env/tools/nf-supervisor-development.lock")
RUN_ID = re.compile(r"^[0-9a-f]{32}$")


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    input_name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.csv$")
    game: str
    model: str = Field(pattern=r"^Auto[A-Za-z0-9]+$")
    mode: Literal["replay", "seal-next"] = "replay"
    backend: Literal["optuna", "ray"] = "optuna"
    sampler: Literal["random", "tpe"] = "tpe"
    seeds: list[int] = Field(default_factory=lambda: [1, 42, 123], min_length=1, max_length=16)
    trials: int = Field(default=30, ge=1, le=1000)
    inner_origins: int = Field(default=5, ge=1, le=100)
    holdout: int = Field(default=50, ge=1)
    folds: int = Field(default=5, ge=1, le=100)
    test_size: int = Field(default=10, ge=1)
    min_train: int = Field(default=300, ge=3)
    target_draw_no: int | None = Field(default=None, ge=1)
    fixed: dict[str, Any] = Field(default_factory=dict)
    space: dict[str, Any] = Field(default_factory=dict)
    cpus: int = Field(default=2, ge=1, le=8)
    device: Literal["cpu", "gpu"] = "cpu"
    precision: Literal["32-true", "bf16-mixed", "tf32"] = "32-true"
    timeout_seconds: int = Field(default=1800, ge=1, le=86400)
    hpo_timeout_seconds: int | None = Field(default=None, ge=1, le=86400)

    @model_validator(mode="after")
    def validate_request(self) -> RunRequest:
        geometry_for_logical_game(self.game)
        if len(set(self.seeds)) != len(self.seeds) or any(
            not 0 <= seed <= 2**32 - 1 for seed in self.seeds
        ):
            raise ValueError("invalid seeds")
        if (self.mode == "seal-next") != (self.target_draw_no is not None):
            raise ValueError("target_draw_no is required only for seal-next")
        if self.device == "cpu" and self.precision != "32-true":
            raise ValueError("CPU requires 32-true")
        if self.hpo_timeout_seconds and self.hpo_timeout_seconds > self.timeout_seconds:
            raise ValueError("HPO timeout exceeds run timeout")
        canonical_json_bytes(self.model_dump())
        return self


def _json(value: Any) -> str:
    return canonical_json_bytes(value).decode().strip()


def code_identity() -> dict[str, Any]:
    root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.py")):
        digest.update(canonical_json_bytes([str(path.relative_to(root)), sha256_file(path)]))
    versions = {}
    for name in ("neuralforecast", "torch", "ray", "optuna", "pydantic", "numpy", "pandas",
                 "xlstm", "mlstm-kernels"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = "NOT_INSTALLED"
    try:
        commit = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL, text=True, timeout=5,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        commit = "UNAVAILABLE"
    return {"source_sha256": digest.hexdigest(), "git_commit": commit,
            "python": sys.version, "versions": versions}


class RunStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.inbox = self.root / "inbox"
        self.inbox.mkdir(mode=0o700, exist_ok=True)
        self.runs = self.root / "runs"
        self.runs.mkdir(mode=0o700, exist_ok=True)
        self.db = self.root / "registry.sqlite3"
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs(
                    run_id TEXT PRIMARY KEY, parent_id TEXT, attempt INTEGER NOT NULL,
                    created TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    request TEXT NOT NULL, identity TEXT NOT NULL, input_sha256 TEXT NOT NULL,
                    status TEXT NOT NULL, result TEXT);
                CREATE TABLE IF NOT EXISTS events(
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
                    at TEXT NOT NULL, status TEXT NOT NULL, detail TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS run_status ON runs(status, created);
                CREATE TABLE IF NOT EXISTS trials(
                    run_id TEXT NOT NULL, artifact TEXT NOT NULL, trial_index INTEGER NOT NULL,
                    backend TEXT NOT NULL, model_name TEXT NOT NULL, seed INTEGER NOT NULL,
                    hit_at_1 REAL NOT NULL, mae REAL NOT NULL, mse REAL NOT NULL,
                    rmse REAL NOT NULL, score REAL NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY(run_id, artifact, trial_index));
                CREATE TABLE IF NOT EXISTS observations(
                    run_id TEXT NOT NULL, artifact TEXT NOT NULL, phase TEXT NOT NULL,
                    seed INTEGER NOT NULL, draw_no INTEGER NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY(run_id, artifact));
            """)

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.db, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def _row(self, row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        for key in ("request", "identity", "result"):
            if result[key] is not None:
                result[key] = json.loads(result[key])
        return result

    def get(self, run_id: str) -> dict[str, Any]:
        if not RUN_ID.fullmatch(run_id):
            raise KeyError(run_id)
        with self.connection() as db:
            row = db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(run_id)
        return self._row(row)

    def list(self, limit: int = 100) -> list[dict[str, Any]]:
        if not 1 <= limit <= 1000:
            raise ValueError("invalid limit")
        with self.connection() as db:
            rows = db.execute("SELECT * FROM runs ORDER BY created DESC LIMIT ?", (limit,))
            return [self._row(row) for row in rows]

    def events(self, run_id: str) -> list[dict[str, Any]]:
        self.get(run_id)
        with self.connection() as db:
            rows = db.execute("SELECT * FROM events WHERE run_id=? ORDER BY seq", (run_id,))
            return [dict(row) | {"detail": json.loads(row["detail"])} for row in rows]

    def _event(self, db: sqlite3.Connection, run_id: str, status: str, detail: dict) -> None:
        db.execute("INSERT INTO events(run_id,at,status,detail) VALUES(?,?,?,?)",
                   (run_id, utc_now(), status, _json(detail)))

    def _submit(self, request: RunRequest, data: bytes, parent: dict | None = None) -> str:
        if not data or len(data) > MAX_INPUT:
            raise ValueError("invalid CSV size")
        identity = code_identity()
        input_sha = hashlib.sha256(data).hexdigest()
        payload = request.model_dump()
        fingerprint = hashlib.sha256(canonical_json_bytes(
            {"request": payload, "identity": identity, "input_sha256": input_sha}
        )).hexdigest()
        if parent and fingerprint != parent["fingerprint"]:
            raise ValueError("retry fingerprint changed; submit a new experiment")
        run_id = uuid.uuid4().hex
        directory = self.runs / run_id
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if parent and db.execute(
                "SELECT 1 FROM runs WHERE parent_id=?", (parent["run_id"],)
            ).fetchone():
                raise ValueError("retry already exists")
            directory.mkdir(mode=0o700)
            with (directory / "input.csv").open("xb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,NULL)", (
                run_id, parent["run_id"] if parent else None,
                parent["attempt"] + 1 if parent else 1, utc_now(), fingerprint,
                _json(payload), _json(identity), input_sha, "QUEUED",
            ))
            self._event(db, run_id, "QUEUED", {})
        return run_id

    def submit(self, request: RunRequest) -> str:
        source = self.inbox / request.input_name
        if source.is_symlink() or not source.is_file() or source.stat().st_size > MAX_INPUT:
            raise ValueError("input must be a regular CSV in the managed inbox")
        if self.inbox.is_symlink():
            raise ValueError("unsafe inbox")
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise ValueError("input is not a regular file")
            data = handle.read(MAX_INPUT + 1)
        return self._submit(request, data)

    def retry(self, run_id: str) -> str:
        parent = self.get(run_id)
        if parent["status"] not in ("FAILED", "TIMEOUT", "CANCELLED", "BLOCKED"):
            raise ValueError("only unsuccessful terminal runs can be retried")
        if parent["attempt"] >= 3:
            raise ValueError("retry limit reached")
        data = (self.runs / run_id / "input.csv").read_bytes()
        if hashlib.sha256(data).hexdigest() != parent["input_sha256"]:
            raise ValueError("retry input hash mismatch")
        return self._submit(RunRequest.model_validate(parent["request"]), data, parent)

    def claim(self) -> str | None:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute(
                "SELECT 1 FROM runs WHERE status IN ('RUNNING','CANCEL_REQUESTED')"
            ).fetchone():
                raise RuntimeError("BLOCKED_UNRESOLVED_RUNNING_RUN")
            row = db.execute(
                "SELECT run_id FROM runs WHERE status='QUEUED' ORDER BY created LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            run_id = str(row["run_id"])
            db.execute("UPDATE runs SET status='RUNNING' WHERE run_id=?", (run_id,))
            self._event(db, run_id, "RUNNING", {"worker_pid": os.getpid()})
            return run_id

    def cancel(self, run_id: str) -> None:
        self.get(run_id)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT status FROM runs WHERE run_id=?", (run_id,)).fetchone()[0]
            target = {"QUEUED": "CANCELLED", "RUNNING": "CANCEL_REQUESTED"}.get(current)
            if target is None:
                raise ValueError("run cannot be cancelled in its current state")
            db.execute("UPDATE runs SET status=? WHERE run_id=?", (target, run_id))
            self._event(db, run_id, target, {})

    def finish(self, run_id: str, status: str, result: dict[str, Any]) -> None:
        if status not in TERMINAL:
            raise ValueError("invalid terminal state")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT status FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if current is None or current[0] not in ("RUNNING", "CANCEL_REQUESTED"):
                raise RuntimeError("invalid terminal transition")
            if current[0] == "CANCEL_REQUESTED":
                status = "CANCELLED"
            if status == "SUCCEEDED":
                self._import_evidence(db, run_id, result)
            result = {**result, "status": status}
            db.execute("UPDATE runs SET status=?,result=? WHERE run_id=?",
                       (status, _json(result), run_id))
            self._event(db, run_id, status, {"returncode": result.get("returncode")})

    def _import_evidence(self, db: sqlite3.Connection, run_id: str, result: dict) -> None:
        directory = self.runs / run_id
        for name, expected in result.get("artifacts", {}).items():
            path = directory / name
            if path.is_symlink() or sha256_file(path) != expected:
                raise ValueError("artifact hash changed before persistence")
            if not name.startswith("evaluation/") or path.suffix != ".json":
                continue
            payload = json.loads(path.read_text())
            if name.endswith(".trials.json"):
                search = payload["result"]
                for index, trial in enumerate(search["trials"]):
                    ev = trial["evaluation"]
                    db.execute("INSERT INTO trials VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
                        run_id, name, index, search["backend"], ev["model_name"], ev["seed"],
                        ev["hit_at_1"], ev["mae"], ev["mse"], ev["rmse"], ev["score"],
                        _json(trial),
                    ))
            elif {"phase", "draw_no", "seed", "actuals", "predictions"} <= set(payload):
                db.execute("INSERT INTO observations VALUES(?,?,?,?,?,?)", (
                    run_id, name, payload["phase"], payload["seed"], payload["draw_no"],
                    _json(payload),
                ))

    def trial_rows(self, run_id: str, limit: int = 100, offset: int = 0) -> list[dict]:
        self.get(run_id)
        if not 1 <= limit <= 1000 or offset < 0:
            raise ValueError("invalid pagination")
        with self.connection() as db:
            rows = db.execute(
                "SELECT * FROM trials WHERE run_id=? "
                "ORDER BY artifact,trial_index LIMIT ? OFFSET ?",
                (run_id, limit, offset),
            )
            return [dict(row) | {"payload": json.loads(row["payload"])} for row in rows]

    def metrics(self) -> str:
        with self.connection() as db:
            rows = db.execute("SELECT status,count(*) AS n FROM runs GROUP BY status").fetchall()
        lines = ["# TYPE loto_direct_runs gauge"]
        lines.extend(f'loto_direct_runs{{status="{row[0]}"}} {row[1]}' for row in rows)
        return "\n".join(lines) + "\n"


def _command(request: RunRequest, directory: Path) -> list[str]:
    command = [sys.executable, "-m", "loto.optimization.nf_managed_child",
               str(request.cpus), request.backend, request.device, request.mode,
               "--device", request.device, "--precision", request.precision,
               "--csv", str(directory / "input.csv"), "--game", request.game,
               "--model", request.model, "--out", str(directory / "evaluation"),
               "--backend", request.backend, "--sampler", request.sampler,
               "--trials", str(request.trials), "--inner-origins", str(request.inner_origins),
               "--seeds", *map(str, request.seeds)]
    if request.mode == "replay":
        for name in ("holdout", "folds", "test_size", "min_train"):
            command.extend(["--" + name.replace("_", "-"), str(getattr(request, name))])
    else:
        command.extend(["--target-draw-no", str(request.target_draw_no)])
    if request.hpo_timeout_seconds is not None:
        command.extend(["--timeout-seconds", str(request.hpo_timeout_seconds)])
    for field, option in (("fixed", "--fixed-json"), ("space", "--space-json")):
        path = directory / (field + ".json")
        with path.open("xb") as handle:
            handle.write(canonical_json_bytes(getattr(request, field)))
        command.extend([option, str(path)])
    return command


def _terminate(proc: subprocess.Popen) -> None:
    # Linux process-group scope; detached grandchildren require external containment.
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait(timeout=5)


def _execute(store: RunStore, run_id: str, command: list[str], cpus: int,
             timeout: int) -> dict[str, Any]:
    if not hasattr(os, "sched_getaffinity"):
        raise RuntimeError("Linux CPU affinity required")
    available = sorted(os.sched_getaffinity(0))
    if len(available) < cpus:
        raise RuntimeError("insufficient allowed CPUs")
    directory = store.runs / run_id
    selected = available[:cpus]
    env = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "TZ")
           if key in os.environ}
    home = directory / "home"
    home.mkdir(mode=0o700)
    temp = directory / "tmp"
    temp.mkdir(mode=0o700)
    device = store.get(run_id)["request"]["device"]
    env.update(HOME=str(home), TMPDIR=str(temp),
               CUDA_VISIBLE_DEVICES="0" if device == "gpu" else "",
               PYTHONPATH=str(Path(__file__).resolve().parents[2]),
               PYTHONDONTWRITEBYTECODE="1", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1",
               MKL_NUM_THREADS="1", NUMEXPR_NUM_THREADS="1", RAY_ADDRESS="local",
               RAY_USAGE_STATS_ENABLED="0")
    # Apply affinity before importing any numerical libraries in the child.
    wrapped = [sys.executable, "-c",
               "import os,sys;os.sched_setaffinity(0,"
               "set(map(int,sys.argv[1].split(','))));os.execv(sys.argv[2],sys.argv[2:])",
               ",".join(map(str, selected)), *command]
    start = time.monotonic()
    status = "FAILED"
    last_watchdog = 0.0
    with (
        (directory / "stdout.log").open("xb") as stdout,
        (directory / "stderr.log").open("xb") as stderr,
    ):
        proc = subprocess.Popen(wrapped, cwd=directory, env=env, stdin=subprocess.DEVNULL,
                                stdout=stdout, stderr=stderr, start_new_session=True)
        try:
            while proc.poll() is None:
                if device == "gpu" and time.monotonic() - last_watchdog >= 5:
                    from loto.optimization.nf_gpu_guard import watchdog
                    watchdog()
                    last_watchdog = time.monotonic()
                if store.get(run_id)["status"] == "CANCEL_REQUESTED":
                    status = "CANCELLED"
                    break
                if time.monotonic() - start >= timeout:
                    status = "TIMEOUT"
                    break
                time.sleep(0.2)
            else:
                status = "SUCCEEDED" if proc.returncode == 0 else "FAILED"
        finally:
            _terminate(proc)
    return {"status": status, "returncode": proc.returncode,
            "elapsed_seconds": time.monotonic() - start, "cpu_affinity": selected,
            "device": device, "pid": proc.pid}


def _artifacts(directory: Path) -> dict[str, str]:
    paths = [p for p in directory.iterdir() if p.is_file() and not p.is_symlink()]
    evaluation = directory / "evaluation"
    if evaluation.is_dir() and not evaluation.is_symlink():
        paths += [p for p in evaluation.glob("*.json") if p.is_file() and not p.is_symlink()]
    return {str(p.relative_to(directory)): sha256_file(p) for p in sorted(paths)}


def work_once(store: RunStore, lock_path: Path = DEFAULT_LOCK) -> dict[str, Any] | None:
    import fcntl

    with lock_path.open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        run_id = store.claim()
        if run_id is None:
            return None
        row = store.get(run_id)
        directory = store.runs / run_id
        result: dict[str, Any] = {"status": "BLOCKED"}
        try:
            request = RunRequest.model_validate(row["request"])
            if row["identity"] != code_identity():
                raise ValueError("code/runtime identity changed")
            if sha256_file(directory / "input.csv") != row["input_sha256"]:
                raise ValueError("input hash changed")
            if store.get(run_id)["status"] == "CANCEL_REQUESTED":
                result = {"status": "CANCELLED"}
            else:
                if request.device == "gpu":
                    from loto.optimization.nf_gpu_guard import gpu_lease, parallel_owner
                    if lock_path.resolve() != DEFAULT_LOCK.resolve():
                        if not parallel_owner() or lock_path.resolve() != (store.root / "case.lock").resolve():
                            raise RuntimeError("GPU_REQUIRES_COMMON_DEVELOPMENT_LOCK")
                    with gpu_lease():
                        result = _execute(store, run_id, _command(request, directory), request.cpus,
                                          request.timeout_seconds)
                else:
                    result = _execute(store, run_id, _command(request, directory), request.cpus,
                                      request.timeout_seconds)
            if result["status"] == "SUCCEEDED":
                summary = json.loads((directory / "evaluation/summary.json").read_text())
                expected = ("HISTORICAL_REPLAY_COMPLETED" if request.mode == "replay"
                            else "PREDICTION_LOCALLY_SEALED")
                if summary.get("status") != expected:
                    raise ValueError("unexpected evaluation summary")
                result["audit"] = audit_evaluation(directory, request)
                if row["identity"] != code_identity():
                    raise ValueError("code/runtime identity changed during execution")
                if sha256_file(directory / "input.csv") != row["input_sha256"]:
                    raise ValueError("input changed during execution")
                result["summary"] = summary
        except Exception as exc:
            # Store type only; traceback may contain paths or credentials.
            result = {**result, "status": "FAILED", "error_type": type(exc).__name__}
        result["artifacts"] = _artifacts(directory)
        try:
            store.finish(run_id, result["status"], result)
        except (ValueError, OSError, sqlite3.Error) as exc:
            result = {**result, "status": "FAILED", "persistence_error": type(exc).__name__}
            store.finish(run_id, "FAILED", result)
        return store.get(run_id)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    submit = commands.add_parser("submit")
    submit.add_argument("--request", type=Path, required=True)
    for name in ("show", "cancel", "retry", "events"):
        commands.add_parser(name).add_argument("run_id")
    trial_query = commands.add_parser("trials")
    trial_query.add_argument("run_id")
    trial_query.add_argument("--limit", type=int, default=100)
    trial_query.add_argument("--offset", type=int, default=0)
    commands.add_parser("list")
    commands.add_parser("metrics")
    worker = commands.add_parser("work-once")
    worker.add_argument("--lock", type=Path, default=DEFAULT_LOCK)
    args = parser.parse_args()
    store = RunStore(args.root)
    if args.command == "submit":
        result = {"run_id": store.submit(RunRequest.model_validate_json(args.request.read_bytes()))}
    elif args.command == "show":
        result = store.get(args.run_id)
    elif args.command == "events":
        result = store.events(args.run_id)
    elif args.command == "list":
        result = store.list()
    elif args.command == "trials":
        result = store.trial_rows(args.run_id, args.limit, args.offset)
    elif args.command == "metrics":
        print(store.metrics(), end="")
        return
    elif args.command == "cancel":
        store.cancel(args.run_id)
        result = store.get(args.run_id)
    elif args.command == "retry":
        result = {"run_id": store.retry(args.run_id)}
    else:
        result = work_once(store, args.lock)
    print(json.dumps(result, indent=2, allow_nan=False))
    if args.command == "work-once" and result and result["status"] != "SUCCEEDED":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
