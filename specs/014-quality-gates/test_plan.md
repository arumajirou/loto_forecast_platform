# 014 Quality gates — test plan

| Level | File | Covers |
|---|---|---|
| Unit | tests/sdd/test_check_pip_audit_baseline.py | REQ-002 (GREEN now) |
| Unit | tests/sdd/test_check_spec_trace.py | REQ-004..007, REQ-014 (GREEN since T-1403) |
| Unit | tests/sdd/test_ledger.py | REQ-008..013 (GREEN since T-1404) |
| Static | tests/sdd/test_ci_quality_gates.py | REQ-001, REQ-003 (CI step presence and pins) |
| Static | tests/sdd/test_ci_trace_gate.py | REQ-015 (RED until T-1405) |
| CI | ci.yml steps on the Draft PR | REQ-001..003 end to end |

Satisfiability: a scratch reference implementation passed all tests in tests/sdd (64) on 2026-12-21 and was discarded.
Local simulation 2026-12-21: secret scan 0 new findings (planted fake secret caught); pip-audit known=171 new=0; scoped mypy clean.
