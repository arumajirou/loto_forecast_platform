# 014 Quality gates — design

## Files
```
.secrets.baseline                         NEW  detect-secrets 1.5.0, entropy plugins disabled (SHA pins)
.github/pip-audit-baseline.txt            NEW  171 reviewed (package, vuln id) pairs, 2026-12-21
.github/check_pip_audit_baseline.py       NEW  baseline comparison, fail closed           (claude, done)
.github/mypy-scope.txt                    NEW  paths for scoped mypy
.github/workflows/ci.yml                  MODIFIED  3 steps after the Ruff lint gate      (claude, done)
scripts/sdd/check_spec_trace.py           NEW  converge checker                           (local-llm, T-1403)
scripts/sdd/ledger.py                     NEW  ledger validate/append/check_verified      (local-llm, T-1404)
```

## check_spec_trace.py interface
```python
@dataclass(frozen=True)
class Finding:
    code: str      # REQ_WITHOUT_TEST | UNKNOWN_REQ | TEST_NOT_FOUND | TEST_HASH_MISMATCH | TEST_FILE_MISSING
    message: str   # names the REQ id, test name or file path
def check_spec(spec_dir: Path, repo_root: Path) -> list[Finding]
def main(argv: list[str] | None = None) -> int   # [--repo-root PATH] SPEC_DIR...; 0 / 1 / 2
```
- Requirements = IDs in table rows that start with `| REQ-NNN |` in requirements.md (prose mentions ignored).
- trace.csv columns: req_id, test, task. A test is a pytest name when it starts with `test_`.
- Hashed test files = every `test_hash` mapping (path → `sha256:<hex>`) in tasks.yaml; paths are relative to repo_root.
- TEST_NOT_FOUND: no `def <name>(` in the hashed files.
- Exit 2 when a SPEC_DIR has no requirements.md.

## ledger.py interface
```python
KINDS = {"red", "green_attempt", "review", "runtime_certification", "evaluation", "judge", "gate"}
STATUSES = {the 7 AGENTS.md statuses}
def validate_line(entry: dict[str, Any]) -> list[str]     # [] when valid
def read_lines(path: Path) -> list[dict[str, Any]]        # [] when the file does not exist
def append_line(path: Path, entry: dict[str, Any]) -> None   # ValueError on invalid or duplicate run_id
def check_verified(entries: list[dict[str, Any]], task_id: str) -> bool
def main(argv: list[str] | None = None) -> int            # validate PATH | append PATH --json STR
```
Field rules: `pm/ledger-schema.md` (incl. `implementer`). run_id `^\d{8}T\d{6}Z-T\d{4}-[0-9a-f]{6}$`;
task_id `^T-\d{4}$`; SHAs lowercase hex; ints are not bools. Kind-specific required fields:
green_attempt → test_hash_ok, changed_paths, repairs (0–5), first_try_pass; review → test_hash_ok,
changed_paths, implementer; judge → implementer, decision; runtime_certification → peak_vram_bytes ≥ 0;
evaluation → metrics (object). Private path patterns: `/home/`, `/Users/`, `\Users\`.

## Judge separation (G-5 rule)
The implementer model never reviews its own task. Enforced in data by REQ-009/REQ-012 and in process by
`.claude/skills/forecast-sdd-orchestrator/SKILL.md`.
