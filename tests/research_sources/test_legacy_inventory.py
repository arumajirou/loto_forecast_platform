from __future__ import annotations

from pathlib import Path

import pytest

from loto.registry.legacy_inventory import duplicate_groups, inspect_asset, inventory_batch


@pytest.mark.parametrize(
    "name,raw,status",
    [
        ("a.json", b'{"x":', "INVALID_JSON"),
        ("a.json", b'{"x":1,"x":2}', "DUPLICATE_JSON_KEY"),
        ("a.json", b'{"x":NaN}', "NONFINITE_JSON"),
        ("a.json", b'{"x":1e999}', "NONFINITE_JSON"),
        ("a.json", b'\xff', "ENCODING_ERROR"),
        ("a.json", b'[]', "UNSUPPORTED_JSON_STRUCTURE"),
        ("a.jsonl", b'{"x":1}\n{"x":2}\n', "PARSED"),
        ("a.pkl", b'not a pickle', "OPAQUE"),
    ],
)
def test_format_classification(tmp_path: Path, name: str, raw: bytes, status: str) -> None:
    path = tmp_path / name
    path.write_bytes(raw)
    record = inspect_asset(tmp_path, name)
    assert record.format_status == status
    assert record.status == "LEGACY_UNVERIFIED"
    assert path.read_bytes() == raw


def test_duplicate_bytes_preserve_both_paths(tmp_path: Path) -> None:
    for name in ("a.json", "b.json"):
        (tmp_path / name).write_text("{}", encoding="utf-8")
    records = inventory_batch(tmp_path, ("a.json", "b.json"))
    assert records[0].sha256 == records[1].sha256
    assert duplicate_groups(records) == {records[0].sha256: ("a.json", "b.json")}


def test_resume_rechecks_prior_assets(tmp_path: Path) -> None:
    for name in ("a.json", "b.json"):
        (tmp_path / name).write_text("{}", encoding="utf-8")
    paths = ("a.json", "b.json")
    first = inventory_batch(tmp_path, paths, batch_size=1)
    assert len(inventory_batch(tmp_path, paths, completed=first)) == 2
    (tmp_path / "a.json").write_text('{"x":1}', encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        inventory_batch(tmp_path, paths, completed=first)


def test_metadata_never_implies_certification(tmp_path: Path) -> None:
    (tmp_path / "a.json").write_text(
        '{"dataset_hash":"a","protocol_hash":"b","model_revision":"c","seed":1,"fold_id":"f"}',
        encoding="utf-8",
    )
    result = inspect_asset(tmp_path, "a.json")
    assert not result.missing_provenance
    assert result.status == "LEGACY_UNVERIFIED"


def test_parse_limit(tmp_path: Path) -> None:
    (tmp_path / "a.json").write_text('{"x":1}', encoding="utf-8")
    assert inspect_asset(tmp_path, "a.json", parse_limit=2).format_status == "PARSE_LIMIT"


def test_rejects_symlink_and_escape(tmp_path: Path) -> None:
    (tmp_path / "a.json").write_text("{}", encoding="utf-8")
    (tmp_path / "link.json").symlink_to(tmp_path / "a.json")
    for path in ("link.json", "../outside.json", str(tmp_path / "a.json")):
        with pytest.raises(ValueError):
            inspect_asset(tmp_path, path)
