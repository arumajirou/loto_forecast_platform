from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from scripts.verify_optional_runtime_linux import EXPECTED_CASES, junit_pass, locked_requirements


def package(name: str, version: str = "1.0", **fields) -> dict:
    return {
        "name": name,
        "version": version,
        "source": {"registry": "https://pypi.org/simple"},
        "wheels": [{"hash": "sha256:" + "a" * 64}],
        **fields,
    }


def test_locked_transitive_closure_and_marker():
    root = package(
        "root",
        dependencies=[
            {"name": "child"},
            {"name": "conditional", "marker": "sys_platform == 'never'"},
        ],
    )
    child = package("child", dependencies=[{"name": "leaf"}])
    leaf = package("leaf", **{"resolution-markers": ["sys_platform != 'never'"]})
    inactive = package("leaf", "2.0", **{"resolution-markers": ["sys_platform == 'never'"]})
    rows = locked_requirements({"package": [root, child, leaf, inactive]}, ("root",))
    assert set(rows) == {"root", "child", "leaf"}
    assert rows["leaf"] == "leaf==1.0 --hash=sha256:" + "a" * 64


@pytest.mark.parametrize("case", ["source", "wheel", "hash", "ambiguous", "extra"])
def test_unsafe_or_unresolved_lock_fails(case):
    root = package("root")
    entries = [root]
    if case == "source":
        root["source"] = {"registry": "https://example.invalid/simple"}
    elif case == "wheel":
        root["wheels"] = []
    elif case == "hash":
        root["wheels"] = [{"hash": "invalid"}]
    elif case == "ambiguous":
        entries.append(package("root", "2.0"))
    else:
        root["dependencies"] = [{"name": "child", "extra": ["optional"]}]
        entries.append(package("child"))
    with pytest.raises(ValueError):
        locked_requirements({"package": entries}, ("root",))


@pytest.mark.parametrize("case", ["pass", "skip", "failure", "error", "missing", "duplicate"])
def test_junit_gate_requires_every_case(tmp_path: Path, case):
    names = sorted(EXPECTED_CASES)
    if case == "missing":
        names.pop()
    if case == "duplicate":
        names[-1] = names[0]
    suite = ET.Element("testsuite")
    for name in names:
        ET.SubElement(suite, "testcase", name=name)
    if case in {"skip", "failure", "error"}:
        ET.SubElement(suite[0], "skipped" if case == "skip" else case)
    path = tmp_path / "pytest.xml"
    ET.ElementTree(suite).write(path)
    assert junit_pass(path) == (case == "pass")
