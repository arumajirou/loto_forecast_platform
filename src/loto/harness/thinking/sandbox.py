"""Run a program written by the model without network and without access to the user's files."""

from __future__ import annotations

import resource
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

MEMORY_BYTES = 2 * 1024**3
OUTPUT_LIMIT = 20_000


@dataclass(frozen=True)
class RunResult:
    ok: bool
    stdout: str
    stderr: str
    seconds: float


def _limits(cpu_seconds: int) -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1_000_000, 1_000_000))


def _python_roots(python: Path) -> list[str]:
    """Directories the interpreter needs, also those its chain of links goes through: uv points
    a venv at cpython-3.13-..., which is itself a link to cpython-3.13.13-..."""
    roots = [sys.base_prefix, sys.prefix]
    while python.is_symlink():
        python = python.parent / python.readlink()
        roots.append(str(python.parent.parent))
    return [root for root in dict.fromkeys(roots) if root != "/usr"]


def _argv(script_dir: Path) -> list[str]:
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        raise RuntimeError("bwrap (package bubblewrap) is not installed")
    argv = [bwrap, "--unshare-all", "--die-with-parent", "--new-session", "--clearenv"]
    for path in ("/usr", "/lib", "/lib64", "/bin", "/etc/ld.so.cache"):
        argv += ["--ro-bind-try", path, path]
    argv += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    for root in _python_roots(Path(sys.executable)):
        argv += ["--ro-bind", root, root]
    argv += ["--ro-bind", str(script_dir), "/work", "--chdir", "/tmp"]
    return [*argv, sys.executable, "-I", "/work/main.py"]


def available() -> str:
    """Empty when programs can be isolated here, else the reason why not."""
    try:
        result = run_python("print(6 * 7)", timeout=20)
    except RuntimeError as exc:
        return str(exc)
    return "" if result.stdout.strip() == "42" else f"test program failed: {result.stderr[:300]}"


def run_python(code: str, timeout: float = 20.0, *, isolated: bool = True) -> RunResult:
    """`isolated=False` is for the tests of this package only: it runs `code` with your rights."""
    with tempfile.TemporaryDirectory(prefix="thinking-") as name, tempfile.TemporaryFile() as out:
        work = Path(name)
        (work / "main.py").write_text(code, encoding="utf-8")
        argv = _argv(work) if isolated else [sys.executable, "-I", str(work / "main.py")]
        started = time.monotonic()
        with tempfile.TemporaryFile() as err:
            try:
                code_ = subprocess.run(
                    argv,
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=err,
                    cwd=work,
                    timeout=timeout,
                    preexec_fn=lambda: _limits(int(timeout) + 1),
                ).returncode
                note = ""
            except subprocess.TimeoutExpired:
                code_, note = -1, f"stopped after {timeout:g} seconds"
            seconds = time.monotonic() - started
            out.seek(0)
            err.seek(0)
            stdout = out.read(OUTPUT_LIMIT).decode(errors="replace")
            stderr = err.read().decode(errors="replace")[-2000:]
    return RunResult(code_ == 0, stdout, stderr + note, seconds)
