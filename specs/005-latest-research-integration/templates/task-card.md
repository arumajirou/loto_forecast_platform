---
id: T-NNNN
spec: specs/NNN-slug/requirements.md#REQ-NNN
owner: local-llm            # claude | local-llm | human
status: PROPOSED            # AGENTS.md statuses only
depends_on: []
allowed_paths:
  - path/to/file.py
forbidden_paths:
  - tests/**
  - uv.lock
  - pyproject.toml
max_repairs: 5
test_hash: ""               # sha256 of the test files, filled by the test-writing task
done_when: "uv run pytest -q path/to/test_file.py"   # judged by exit code only
---
# Goal
One sentence: what must be true when done_when exits 0.

# Interface (do not change)
Exact signatures with types, return shapes and raised exceptions.

# Reference implementation to imitate
path/to/existing.py lines A-B (included in the context pack)

# Rules
- Edit only allowed_paths. Never edit tests or lock files. No new dependencies.
- Concrete rules only; never "appropriately" or "if needed".

# Steps
1. Run done_when and read the failures.
2. Smallest change in allowed_paths for the first failure.
3. Re-run; stop at exit 0 or max_repairs.
4. Report in the forecast-adapter-tdd format.
