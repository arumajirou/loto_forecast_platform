from __future__ import annotations

import asyncio
import hashlib
import os
import subprocess
from pathlib import Path

import pytest

from loto.harness.errors import UnsafeOperation
from loto.harness.loop.workspace import CommandResult, GitCheckpointManager, SafeCommandRunner

NAMES = ("HEAD.txt", "status.txt", "working.patch", "staged.patch")
HEAD = "a" * 40


class FixtureRunner(SafeCommandRunner):
    def __init__(self, root: Path, *, fail_at: int = -1, mode: str = "exit") -> None:
        super().__init__([str(root)])
        self.fail_at = fail_at
        self.mode = mode
        self.calls = 0

    async def run(
        self,
        args: list[str],
        *,
        cwd: str,
        timeout: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandResult:
        index = self.calls
        self.calls += 1
        text = HEAD + "\n" if args[1] == "rev-parse" else f"fixture-{index}\n"
        code = 0
        timed_out = False
        if index == self.fail_at:
            if self.mode == "exit":
                code = 1
            elif self.mode == "timeout":
                timed_out = True
            elif self.mode == "invalid":
                text = "not-a-sha\n"
            elif self.mode == "changed":
                text = "b" * 40 + "\n"
        return CommandResult(tuple(args), cwd, code, text, "", timed_out)


def checkpoint(runner: SafeCommandRunner, root: Path, out: Path) -> dict[str, str]:
    return asyncio.run(GitCheckpointManager(runner).checkpoint(str(root), str(out)))


@pytest.mark.parametrize("index", range(5))
@pytest.mark.parametrize("mode", ["exit", "timeout"])
def test_failed_command_preserves_existing_checkpoint(
    tmp_path: Path, index: int, mode: str
) -> None:
    out = tmp_path / "old"
    out.mkdir()
    for name in NAMES:
        (out / name).write_bytes(b"previous evidence\n")
    runner = FixtureRunner(tmp_path, fail_at=index, mode=mode)
    with pytest.raises(UnsafeOperation):
        checkpoint(runner, tmp_path, out)
    assert runner.calls == index + 1
    assert all((out / name).read_bytes() == b"previous evidence\n" for name in NAMES)


@pytest.mark.parametrize("index, mode", [(0, "invalid"), (4, "changed"), (4, "invalid")])
def test_invalid_or_changed_head_never_publishes(tmp_path: Path, index: int, mode: str) -> None:
    out = tmp_path / "new"
    with pytest.raises(UnsafeOperation):
        checkpoint(FixtureRunner(tmp_path, fail_at=index, mode=mode), tmp_path, out)
    assert not out.exists()


def test_success_hashes_include_staged_bytes(tmp_path: Path) -> None:
    out = tmp_path / "new"
    runner = FixtureRunner(tmp_path)
    result = checkpoint(runner, tmp_path, out)
    assert runner.calls == 5
    assert result["head"] == HEAD
    assert result["checkpoint_root"] == str(out)
    generation = Path(result["artifact_dir"])
    for key, name in (
        ("status_sha256", "status.txt"),
        ("diff_sha256", "working.patch"),
        ("staged_sha256", "staged.patch"),
    ):
        assert result[key] == hashlib.sha256((generation / name).read_bytes()).hexdigest()


@pytest.mark.skipif(os.name != "posix", reason="POSIX symlink fixture")
def test_existing_symlink_target_not_overwritten(tmp_path: Path) -> None:
    outside = tmp_path / "protected"
    outside.write_bytes(b"protected\n")
    out = tmp_path / "checkpoint"
    out.mkdir()
    (out / "working.patch").symlink_to(outside)
    result = checkpoint(FixtureRunner(tmp_path), tmp_path, out)
    assert outside.read_bytes() == b"protected\n"
    assert (out / "working.patch").is_symlink()
    assert not (Path(result["artifact_dir"]) / "working.patch").is_symlink()


def test_real_git_checkpoint_contains_staged_and_unstaged_diff(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    path = repo / "sample.txt"
    path.write_text("initial\n", encoding="utf-8")
    git("add", "sample.txt")
    git("commit", "-qm", "fixture")
    path.write_text("staged\n", encoding="utf-8")
    git("add", "sample.txt")
    path.write_text("working\n", encoding="utf-8")
    out = tmp_path / "checkpoint"
    result = checkpoint(SafeCommandRunner([str(tmp_path)]), repo, out)
    out = Path(result["artifact_dir"])
    assert "+staged" in (out / "staged.patch").read_text()
    assert "+working" in (out / "working.patch").read_text()
    staged_hash = hashlib.sha256((out / "staged.patch").read_bytes()).hexdigest()
    assert result["staged_sha256"] == staged_hash
    assert path.read_text() == "working\n"


def test_resume_rejects_changed_artifact(tmp_path: Path) -> None:
    out = tmp_path / "checkpoint"
    runner = FixtureRunner(tmp_path)
    result = checkpoint(runner, tmp_path, out)
    manager = GitCheckpointManager(runner)
    assert (
        manager.verify_checkpoint(
            str(out), expected_head=HEAD, expected_manifest_sha256=result["manifest_sha256"]
        )
        == result
    )
    (Path(result["artifact_dir"]) / "status.txt").write_text("changed")
    with pytest.raises(UnsafeOperation, match="artifact hash"):
        manager.verify_checkpoint(str(out))


def test_failed_pointer_publish_preserves_generation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = tmp_path / "checkpoint"
    runner = FixtureRunner(tmp_path)
    first = checkpoint(runner, tmp_path, out)
    original = Path.replace

    def fail_current(self: Path, target: Path) -> Path:
        if target.name == "CURRENT":
            raise OSError("injected pointer failure")
        return original(self, target)

    monkeypatch.setattr(Path, "replace", fail_current)
    with pytest.raises(OSError, match="injected"):
        checkpoint(FixtureRunner(tmp_path), tmp_path, out)
    assert GitCheckpointManager(runner).verify_checkpoint(str(out)) == first
    assert len(list(out.glob("generation-*"))) == 1


def test_resume_rejects_wrong_trusted_hash(tmp_path: Path) -> None:
    out = tmp_path / "checkpoint"
    runner = FixtureRunner(tmp_path)
    checkpoint(runner, tmp_path, out)
    with pytest.raises(UnsafeOperation, match="trusted manifest"):
        GitCheckpointManager(runner).verify_checkpoint(
            str(out),
            expected_manifest_sha256="0" * 64,
        )


def test_new_generation_preserves_previous_evidence(tmp_path: Path) -> None:
    out = tmp_path / "checkpoint"
    first = checkpoint(FixtureRunner(tmp_path), tmp_path, out)
    second = checkpoint(FixtureRunner(tmp_path), tmp_path, out)
    assert first["artifact_dir"] != second["artifact_dir"]
    assert Path(first["artifact_dir"]).is_dir()
    assert GitCheckpointManager(FixtureRunner(tmp_path)).verify_checkpoint(str(out)) == second
