"""Stored weight ledger entries used by subprocess providers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def load_ledger(path: Path, repo_id: str) -> dict[str, Any]:
    """Return the ledger entry for ``repo_id``.

    The ledger JSON is an object keyed by repo id. A missing file means no
    entries, so any lookup then raises ``KeyError``.
    """
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        data = {}
    return data[repo_id]
