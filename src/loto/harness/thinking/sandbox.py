"""Run a program written by the model without network and without access to the user's files."""

from __future__ import annotations

import os
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .languages import LANGUAGES, tools_dir

MEMORY_BYTES = 2 * 1024**3
OUTPUT_LIMIT = 20_000
FILE_BYTES = 1_000_000


@dataclass(frozen=True)
class RunResult:
    ok: bool
    stdout: str
    stderr: str
    seconds: float


def _limits(cpu_seconds: int, compiler: bool) -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    # Go, GHC, Lean and SBCL reserve far more addresses than they use, so for the languages with
    # a compiler only the memory that can be written is limited, and executables may be written.
    memory = resource.RLIMIT_DATA if compiler else resource.RLIMIT_AS
    resource.setrlimit(memory, (MEMORY_BYTES, MEMORY_BYTES))
    size = FILE_BYTES * (64 if compiler else 1)
    resource.setrlimit(resource.RLIMIT_FSIZE, (size, size))


def _ends(text: str, size: int = 700) -> str:
    """The start and the end: some tools name the error first, others last."""
    return text if len(text) <= 2 * size else f"{text[:size]}\n...\n{text[-size:]}"


def _python_roots(python: Path) -> list[str]:
    """Directories the interpreter needs, also those its chain of links goes through: uv points
    a venv at cpython-3.13-..., which is itself a link to cpython-3.13.13-..."""
    roots = [sys.base_prefix, sys.prefix]
    while python.is_symlink():
        python = python.parent / python.readlink()
        roots.append(str(python.parent.parent))
    return [root for root in dict.fromkeys(roots) if root != "/usr"]


def _command(language: str, file: str) -> tuple[list[str], dict[str, str]]:
    """What to run and the variables it needs."""
    if language == "python":
        return [sys.executable, "-I", file], {}
    spec, tools = LANGUAGES[language], str(tools_dir())

    def fill(text: str) -> str:
        return text.replace("{tools}", tools).replace("{file}", file)

    env = {"PATH": f"{tools}/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8"}
    env |= {key: fill(value) for key, value in spec.env.items()}
    return [fill(part) for part in spec.argv], env


def _argv(script_dir: Path, language: str) -> list[str]:
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        raise RuntimeError("bwrap (package bubblewrap) is not installed")
    argv = [bwrap, "--unshare-all", "--die-with-parent", "--new-session", "--clearenv"]
    for path in ("/usr", "/lib", "/lib64", "/bin", "/etc/ld.so.cache"):
        argv += ["--ro-bind-try", path, path]
    argv += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    python = language == "python"
    roots = _python_roots(Path(sys.executable)) if python else [str(tools_dir())]
    for root in roots:
        argv += ["--ro-bind", root, root]
    command, env = _command(language, f"/work/{LANGUAGES[language].file}")
    for key, value in env.items():
        argv += ["--setenv", key, value]
    argv += ["--ro-bind", str(script_dir), "/work", "--chdir", "/tmp"]
    return [*argv, *command]


def available(language: str = "python") -> str:
    """Empty when programs can be isolated here, else the reason why not."""
    spec = LANGUAGES[language]
    try:
        result = run_program(spec.probe, language)
    except RuntimeError as exc:
        return str(exc)
    if result.ok and spec.read(result.stdout) == "42":
        return ""
    return f"{language} test program failed: {(result.stderr or result.stdout)[:300]}"


def run_program(
    code: str, language: str = "python", timeout: float = 20.0, *, isolated: bool = True
) -> RunResult:
    """`isolated=False` is for the tests of this package only: it runs `code` with your rights."""
    with tempfile.TemporaryDirectory(prefix="thinking-") as name, tempfile.TemporaryFile() as out:
        work = Path(name)
        (work / LANGUAGES[language].file).write_text(code, encoding="utf-8")
        if isolated:
            argv, env = _argv(work, language), None
        else:
            argv, extra = _command(language, str(work / LANGUAGES[language].file))
            env = {**os.environ, **extra}
        started = time.monotonic()
        with tempfile.TemporaryFile() as err:
            try:
                code_ = subprocess.run(
                    argv,
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=err,
                    cwd=work,
                    env=env,
                    timeout=timeout,
                    preexec_fn=lambda: _limits(int(timeout) + 1, language != "python"),
                ).returncode
                note = ""
            except subprocess.TimeoutExpired:
                code_, note = -1, f"stopped after {timeout:g} seconds"
            seconds = time.monotonic() - started
            out.seek(0)
            err.seek(0)
            stdout = out.read(OUTPUT_LIMIT).decode(errors="replace")
            stderr = _ends(err.read().decode(errors="replace"))
    return RunResult(code_ in LANGUAGES[language].ok_codes, stdout, stderr + note, seconds)
