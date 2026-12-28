"""T-5016 (issue #481): provider runners locate the repo ``src`` themselves.

Isolated runner environments do not install ``loto``, so each runner must put
``Path(__file__).resolve().parents[1] / "src"`` on ``sys.path`` before any
``loto`` import. Every test spawns ``sys.executable -S -E`` (no site-packages,
PYTHONPATH ignored) in a temporary folder, so an installed ``loto`` is
invisible to the child process.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHRONOS3 = ROOT / "scripts" / "run_chronos_3_provider.py"
GRANITE = ROOT / "scripts" / "run_granite_ttm_provider.py"
TIREX = ROOT / "scripts" / "run_tirex_provider.py"

# ``-S`` hides site-packages, so numpy/pandas/torch must be stubbed (card note).
_LOAD_RUNNER = """\
import importlib.util
import sys
import types

for _name in ("numpy", "pandas", "torch"):
    sys.modules.setdefault(_name, types.ModuleType(_name))

_spec = importlib.util.spec_from_file_location("runner_under_test", sys.argv[1])
assert _spec is not None and _spec.loader is not None
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
"""


def _run_isolated(code: str, runner: Path, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-S", "-E", "-c", code, str(runner)],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_chronos3_runner_imports_loto_without_installed_package(tmp_path: Path) -> None:
    proc = _run_isolated(_LOAD_RUNNER + 'print("CHRONOS3-IMPORT-OK")\n', CHRONOS3, tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert "CHRONOS3-IMPORT-OK" in proc.stdout


@pytest.mark.parametrize("runner", [GRANITE, TIREX], ids=["granite", "tirex"])
def test_runner_puts_src_on_path_so_weight_manifest_imports(tmp_path: Path, runner: Path) -> None:
    proc = _run_isolated(
        _LOAD_RUNNER + "import loto.models.weight_manifest\nprint('WM-OK')\n",
        runner,
        tmp_path,
    )
    assert proc.returncode == 0, proc.stderr
    assert "WM-OK" in proc.stdout
