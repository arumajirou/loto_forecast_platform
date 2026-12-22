"""T-1500 (RED): the weekly report template has a mutation score table (spec 015, REQ-010).

Implementer (T-1503) must not edit this file.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "specs" / "005-latest-research-integration" / "pm" / "progress-report.md"
HEADER = "| Module | Killed | Survived | Timeout | Score | >= 0.70 | Ledger run_id |"


def test_report_template_has_mutation_table() -> None:
    lines = TEMPLATE.read_text(encoding="utf-8").splitlines()
    heading = lines.index("### Mutation score")
    assert lines[heading + 1] == HEADER
    assert lines[heading + 2] == "|---|---|---|---|---|---|---|"
    assert (
        lines.index("### Models")
        < heading
        < lines.index("### Blockers (owner action needed first)")
    )


def test_report_template_keeps_existing_sections() -> None:
    text = TEMPLATE.read_text(encoding="utf-8")
    for heading in (
        "### Tasks this week",
        "### Local LLM metrics (raw, no target until week 3 — Q36)",
        "### Models",
        "### Blockers (owner action needed first)",
        "### Risks changed (risks.md ids)",
        "### Next week",
    ):
        assert text.count(heading) == 1, heading
