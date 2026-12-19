"""Wave G / G3: Hybrid memory retrieval evaluation.

Evaluates LIKE (preserved baseline), SQLite FTS5, BM25, deterministic
hash-embedding and RRF fusion against identical queries and identical
ground-truth judgments, measuring P@K, R@K, MRR and NDCG@K. PostgreSQL FTS /
pgvector arms are readiness-probed only and report ENVIRONMENT_BLOCKED when
the driver or server extension is unavailable — they never write to a real
database, and SQLite arms operate exclusively on isolated copies.
"""

from __future__ import annotations

import hashlib
import math
import re
import sqlite3
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

_DIM = 256
_TOKEN = re.compile(r"[a-z0-9]+")


class QueryJudgment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    query: str
    relevant_ids: list[str] = Field(default_factory=list)


class RetrievalArm(Protocol):
    name: str

    def search(self, query: str, limit: int) -> list[str]: ...


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


class LikeArm:
    """Preserves the existing sqlite_store.search_events LIKE-substring semantics."""

    name = "like"

    def __init__(self, db_path: str | Path) -> None:
        self._conn = sqlite3.connect(str(db_path))
        self._conn.row_factory = sqlite3.Row

    def search(self, query: str, limit: int) -> list[str]:
        escaped = f"%{query.replace('%', '')}%"
        rows = self._conn.execute(
            """
            SELECT event_id FROM memory_events
            WHERE content LIKE ? OR event_type LIKE ? OR source LIKE ?
            ORDER BY sequence DESC LIMIT ?
            """,
            (escaped, escaped, escaped, limit),
        ).fetchall()
        return [row["event_id"] for row in rows]


class Fts5Arm:
    """FTS5 index built inside the isolated SQLite copy."""

    name = "fts5"

    def __init__(self, db_path: str | Path) -> None:
        self._conn = sqlite3.connect(str(db_path))
        self._ensure_index()

    def _ensure_index(self) -> None:
        self._conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS fts_memory USING fts5(event_id UNINDEXED, content)"
        )
        count = self._conn.execute("SELECT COUNT(*) FROM fts_memory").fetchone()[0]
        if count == 0:
            self._conn.execute(
                "INSERT INTO fts_memory(event_id, content) "
                "SELECT event_id, content FROM memory_events"
            )
        self._conn.commit()

    def search(self, query: str, limit: int) -> list[str]:
        match = " ".join(f'"{tok}"' for tok in _tokens(query))
        if not match:
            return []
        rows = self._conn.execute(
            "SELECT event_id FROM fts_memory WHERE fts_memory MATCH ? LIMIT ?",
            (match, limit),
        ).fetchall()
        return [row[0] for row in rows]


def fts5_arm(db_path: str | Path) -> Fts5Arm:
    return Fts5Arm(db_path)


class Bm25Arm:
    name = "bm25"

    def __init__(self, corpus: Sequence[dict[str, Any]], k1: float = 1.5, b: float = 0.75) -> None:
        self._docs = [(str(d["event_id"]), _tokens(str(d.get("content", "")))) for d in corpus]
        self._k1, self._b = k1, b
        lengths = [len(tokens) for _, tokens in self._docs]
        self._avgdl = sum(lengths) / len(lengths) if lengths else 1.0
        self._df: Counter[str] = Counter()
        for _, tokens in self._docs:
            self._df.update(set(tokens))
        self._n = len(self._docs)

    def search(self, query: str, limit: int) -> list[str]:
        q_tokens = _tokens(query)
        scores: list[tuple[float, str]] = []
        for event_id, tokens in self._docs:
            tf = Counter(tokens)
            score = 0.0
            for tok in q_tokens:
                if tok not in tf:
                    continue
                df = self._df.get(tok, 0)
                idf = math.log(1 + (self._n - df + 0.5) / (df + 0.5))
                denom = tf[tok] + self._k1 * (1 - self._b + self._b * len(tokens) / self._avgdl)
                score += idf * tf[tok] * (self._k1 + 1) / denom
            scores.append((score, event_id))
        scores.sort(key=lambda pair: (-pair[0], pair[1]))
        return [event_id for score, event_id in scores if score > 0][:limit]


class HashEmbeddingArm:
    """Deterministic hashed bag-of-words embeddings — no model download required."""

    name = "hash_embedding"

    def __init__(self, corpus: Sequence[dict[str, Any]], dim: int = _DIM) -> None:
        self._dim = dim
        self._vectors = [
            (str(d["event_id"]), self._embed(str(d.get("content", "")))) for d in corpus
        ]

    def _embed(self, text: str) -> Counter[int]:
        vec: Counter[int] = Counter()
        for tok in _tokens(text):
            digest = hashlib.blake2b(tok.encode(), digest_size=4).digest()
            vec[int.from_bytes(digest, "big") % self._dim] += 1
        return vec

    def search(self, query: str, limit: int) -> list[str]:
        qvec = self._embed(query)
        scored: list[tuple[float, str]] = []
        for event_id, vec in self._vectors:
            dot = sum(qvec[i] * vec[i] for i in qvec)
            if dot == 0:
                continue
            norm_q = math.sqrt(sum(v * v for v in qvec.values()))
            norm_d = math.sqrt(sum(v * v for v in vec.values()))
            scored.append((dot / (norm_q * norm_d), event_id))
        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        return [event_id for _, event_id in scored[:limit]]


class _PostgresArmBase:
    name: str = "postgres"

    def __init__(self, dsn: str | None = None, authorized: bool = False) -> None:
        self._dsn = dsn
        self._authorized = authorized

    def status(self) -> dict[str, Any]:
        try:
            import psycopg  # noqa: F401
        except ImportError:
            return {
                "status": "ENVIRONMENT_BLOCKED",
                "available": False,
                "reason": "psycopg_not_installed",
            }
        if not self._dsn or not self._authorized:
            return {
                "status": "ENVIRONMENT_BLOCKED",
                "available": False,
                "reason": "no_authorized_dsn",
            }
        return {"status": "READY", "available": True, "reason": ""}

    def search(self, query: str, limit: int) -> list[str]:
        raise RuntimeError(f"{self.name}: live PostgreSQL search is not authorized")


class PgFtsArm(_PostgresArmBase):
    name = "pg_fts"


class PgvectorArm(_PostgresArmBase):
    name = "pgvector"


def rrf_fuse(rankings: Sequence[Sequence[str]], k: int = 60) -> list[str]:
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, event_id in enumerate(ranking, start=1):
            scores[event_id] = scores.get(event_id, 0.0) + 1.0 / (k + rank)
    return sorted(scores, key=lambda eid: (-scores[eid], eid))


def precision_at_k(retrieved: Sequence[str], relevant: set[str], k: int) -> float:
    return sum(1 for eid in retrieved[:k] if eid in relevant) / k if k else 0.0


def recall_at_k(retrieved: Sequence[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 0.0
    return sum(1 for eid in retrieved[:k] if eid in relevant) / len(relevant)


def mrr(retrieved: Sequence[str], relevant: set[str]) -> float:
    for rank, eid in enumerate(retrieved, start=1):
        if eid in relevant:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(retrieved: Sequence[str], relevant: set[str], k: int) -> float:
    def dcg(ids: Sequence[str]) -> float:
        return sum(
            (1.0 if eid in relevant else 0.0) / math.log2(rank + 1)
            for rank, eid in enumerate(ids[:k], start=1)
        )

    ideal_dcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, min(k, len(relevant)) + 1))
    if ideal_dcg == 0:
        return 0.0
    return dcg(retrieved) / ideal_dcg


def run_hybrid_evaluation(
    *,
    db_path: str | Path,
    corpus: Sequence[dict[str, Any]],
    queries: Sequence[QueryJudgment],
    k: int = 3,
) -> dict[str, Any]:
    executed_arms: dict[str, RetrievalArm] = {
        "like": LikeArm(db_path),
        "fts5": fts5_arm(db_path),
        "bm25": Bm25Arm(corpus),
        "hash_embedding": HashEmbeddingArm(corpus),
    }
    blocked_arms: dict[str, _PostgresArmBase] = {"pg_fts": PgFtsArm(), "pgvector": PgvectorArm()}
    arms: dict[str, Any] = {}
    for name, arm in executed_arms.items():
        per_query = []
        for judgment in queries:
            retrieved = arm.search(judgment.query, k)
            relevant = set(judgment.relevant_ids)
            per_query.append(
                {
                    "query": judgment.query,
                    "relevant_ids": judgment.relevant_ids,
                    "retrieved_ids": retrieved,
                    "precision_at_k": precision_at_k(retrieved, relevant, k),
                    "recall_at_k": recall_at_k(retrieved, relevant, k),
                    "mrr": mrr(retrieved, relevant),
                    "ndcg_at_k": ndcg_at_k(retrieved, relevant, k),
                }
            )
        arms[name] = {"status": "EXECUTED", "per_query": per_query}
    for name, pg_arm in blocked_arms.items():
        arms[name] = pg_arm.status()
    # RRF over executed-arm rankings per query (fusion summary only).
    fused: list[dict[str, Any]] = []
    for judgment in queries:
        rankings = [arm.search(judgment.query, k) for arm in executed_arms.values()]
        fused.append({"query": judgment.query, "rrf_ids": rrf_fuse(rankings, k=60)[:k]})
    arms["rrf_fusion"] = {"status": "EXECUTED", "per_query": fused}
    return {"k": k, "queries": [q.query for q in queries], "arms": arms}
