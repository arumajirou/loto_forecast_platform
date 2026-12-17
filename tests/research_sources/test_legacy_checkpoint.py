from pathlib import Path

import pytest

from loto.registry.legacy_checkpoint import advance_inventory


@pytest.fixture
def assets(tmp_path: Path):
    root = tmp_path / "source"
    root.mkdir()
    for name in ("a.json", "b.json"):
        (root / name).write_text("{}", encoding="utf-8")
    return root, ("a.json", "b.json"), tmp_path / "checkpoint.json"


def test_resume(assets):
    root, paths, checkpoint = assets
    first, digest = advance_inventory(root, paths, checkpoint, batch_size=1)
    assert len(first) == 1
    result, _ = advance_inventory(root, paths, checkpoint, expected_digest=digest)
    assert len(result) == 2
    assert result[0] == first[0]


@pytest.mark.parametrize("case", ["tamper", "manifest", "source", "no_digest", "missing"])
def test_reject_invalid_resume(assets, case):
    root, paths, checkpoint = assets
    _, digest = advance_inventory(root, paths, checkpoint, batch_size=1)
    if case == "tamper":
        checkpoint.write_bytes(checkpoint.read_bytes() + b" ")
    elif case == "manifest":
        paths = paths[::-1]
    elif case == "source":
        (root / paths[0]).write_text('{"x":1}', encoding="utf-8")
    elif case == "no_digest":
        digest = None
    else:
        checkpoint.unlink()
    with pytest.raises(ValueError):
        advance_inventory(root, paths, checkpoint, expected_digest=digest)


def test_checkpoint_outside_source(assets):
    root, paths, _ = assets
    with pytest.raises(ValueError, match="outside"):
        advance_inventory(root, paths, root / "checkpoint.json")


def test_symlink_checkpoint(assets):
    root, paths, checkpoint = assets
    checkpoint.symlink_to(root / paths[0])
    with pytest.raises(ValueError, match="symlink"):
        advance_inventory(root, paths, checkpoint)


def test_failed_resume_preserves_checkpoint(assets):
    root, paths, checkpoint = assets
    _, digest = advance_inventory(root, paths, checkpoint, batch_size=1)
    before = checkpoint.read_bytes()
    (root / paths[1]).unlink()
    with pytest.raises(ValueError):
        advance_inventory(root, paths, checkpoint, expected_digest=digest)
    assert checkpoint.read_bytes() == before
