"""No script or config may fall back to a database password written in the repository."""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENGINE_SCRIPTS = ROOT / "components/loto_forecast_engine/scripts"
RESEARCH = ROOT / "tools/nf_loto_research_closure"
SCRIPTS = (
    "run_local_nf_full_pipeline.sh",
    "run_meta_automodel_create.sh",
    "run_model_save_load_analyze.sh",
)
LITERAL_DEFAULT = re.compile(r"\$\{(?:[A-Z_]*_)?(?:DB_PASSWORD|PGPASSWORD):?-(?!\}|\$)([^}]*)\}")


def _config() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "nf_loto_db_config", RESEARCH / "config/db_config.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_preamble(name: str, password: str | None) -> subprocess.CompletedProcess[str]:
    """Run only the lines up to the DB export, never the pipeline itself."""
    text = (ENGINE_SCRIPTS / name).read_text(encoding="utf-8")
    end = text.index("export DB_HOST DB_PORT DB_USER DB_PASSWORD DB_NAME")
    preamble = text[:end].replace('cd "$ROOT_DIR"', ":")
    env = {key: value for key, value in os.environ.items() if key != "DB_PASSWORD"}
    if password is not None:
        env["DB_PASSWORD"] = password
    return subprocess.run(
        ["bash", "-c", preamble, name], env=env, capture_output=True, text=True, check=False
    )


def test_shell_scripts_have_no_literal_password_default() -> None:
    offenders = [
        path.relative_to(ROOT).as_posix()
        for path in sorted((ROOT / "components").rglob("*.sh"))
        if LITERAL_DEFAULT.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


@pytest.mark.parametrize("name", SCRIPTS)
@pytest.mark.parametrize("password", [None, ""])
def test_scripts_stop_when_the_password_is_missing(name: str, password: str | None) -> None:
    result = _run_preamble(name, password)
    assert result.returncode != 0
    assert "DB_PASSWORD" in result.stderr


@pytest.mark.parametrize("name", SCRIPTS)
def test_scripts_accept_a_password_without_printing_it(name: str) -> None:
    result = _run_preamble(name, "dummy-value-for-test")
    assert result.returncode == 0, result.stderr
    assert "dummy-value-for-test" not in result.stdout + result.stderr


def test_research_config_can_be_displayed_without_a_password() -> None:
    assert "password" not in _config().DB_CONFIG


@pytest.mark.parametrize("password", [None, ""])
def test_research_config_stops_when_the_password_is_missing(
    monkeypatch: pytest.MonkeyPatch, password: str | None
) -> None:
    monkeypatch.delenv("NF_LOTO_DB_PASSWORD", raising=False)
    if password is not None:
        monkeypatch.setenv("NF_LOTO_DB_PASSWORD", password)
    with pytest.raises(RuntimeError, match="NF_LOTO_DB_PASSWORD"):
        _config().connection_kwargs()


def test_research_config_reads_the_password_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NF_LOTO_DB_PASSWORD", "dummy-value-for-test")
    config = _config()
    assert config.connection_kwargs() == {**config.DB_CONFIG, "password": "dummy-value-for-test"}


def test_research_code_connects_only_through_the_checked_helper() -> None:
    files = [*RESEARCH.rglob("*.py"), *RESEARCH.glob("*.ipynb")]
    offenders = [path.name for path in files if "**DB_CONFIG)" in path.read_text(encoding="utf-8")]
    assert offenders == []
