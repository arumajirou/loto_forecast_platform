"""PostgreSQL connection settings. The password comes only from the environment."""

from __future__ import annotations

import os
from typing import Any

PASSWORD_ENV = "NF_LOTO_DB_PASSWORD"

# Safe to display: it never contains the password.
DB_CONFIG: dict[str, Any] = {
    "host": "localhost",
    "port": 5432,
    "database": "postgres",
    "user": "postgres",
}


def connection_kwargs() -> dict[str, Any]:
    """Return the arguments for ``psycopg2.connect``, or stop when no password is set."""
    password = os.environ.get(PASSWORD_ENV, "")
    if not password:
        raise RuntimeError(f"環境変数 {PASSWORD_ENV} に DB のパスワードを設定してください。")
    return {**DB_CONFIG, "password": password}
