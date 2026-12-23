"""Wave G / G3: Hybrid Memory Retrieval evaluation — failing tests first (TDD RED)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from loto.harness.evaluation.hybrid_retrieval import (
    Bm25Arm,
    HashEmbeddingArm,
    LikeArm,
    PgFtsArm,
    PgvectorArm,
    QueryJudgment,
    fts5_arm,
    mrr,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
    rrf_fuse,
    run_hybrid_evaluation,
)

CORPUS = [
    {
        "event_id": "e1",
        "event_type": "observation",
        "source": "s1",
        "content": "alpha battery voltage anomaly",
    },
    {
        "event_id": "e2",
        "event_type": "observation",
        "source": "s2",
        "content": "gamma battery temperature drift",
    },
    {
        "event_id": "e3",
        "event_type": "decision",
        "source": "s3",
        "content": "alpha recalibration scheduled",
    },
    {
        "event_id": "e4",
        "event_type": "learning",
        "source": "s4",
        "content": "unrelated weather notes",
    },
]
QUERIES = [
    QueryJudgment(query="alpha", relevant_ids=["e1", "e3"]),
    QueryJudgment(query="battery", relevant_ids=["e1"]),
]


def build_sqlite_copy(path: Path) -> Path:
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE memory_events (event_id TEXT, event_type TEXT, "
        "source TEXT, content TEXT, sequence INTEGER)"
    )
    for i, row in enumerate(CORPUS):
        conn.execute(
            "INSERT INTO memory_events VALUES (?,?,?,?,?)",
            (row["event_id"], row["event_type"], row["source"], row["content"], i),
        )
    conn.commit()
    conn.close()
    return path


def test_like_arm_preserves_substring_semantics(tmp_path: Path) -> None:
    db = build_sqlite_copy(tmp_path / "copy.db")
    arm = LikeArm(db)
    ids = arm.search("alpha", limit=5)
    assert set(ids) == {"e1", "e3"}
    # Original DB untouched: content unchanged.
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM memory_events").fetchone()[0] == 4
    conn.close()


def test_fts5_arm_isolated_copy(tmp_path: Path) -> None:
    db = build_sqlite_copy(tmp_path / "copy.db")
    arm = fts5_arm(db)
    ids = arm.search("alpha", limit=5)
    assert set(ids) == {"e1", "e3"}
    # FTS index must live in the copy, not the original.
    conn = sqlite3.connect(db)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert any(t.startswith("fts_") for t in tables)
    conn.close()


def test_bm25_ranks_containing_docs_first() -> None:
    arm = Bm25Arm(CORPUS)
    ids = arm.search("alpha", limit=4)
    assert set(ids[:2]) == {"e1", "e3"}
    assert "e4" not in ids[:2]


def test_hash_embedding_deterministic_and_no_download() -> None:
    arm = HashEmbeddingArm(CORPUS)
    first = arm.search("alpha", limit=3)
    second = HashEmbeddingArm(CORPUS).search("alpha", limit=3)
    assert first == second  # deterministic, model-free
    assert set(first[:2]) == {"e1", "e3"}


def test_pg_arms_report_environment_blocked_without_writes() -> None:
    for arm in (PgFtsArm(), PgvectorArm()):
        status = arm.status()
        assert status["status"] == "ENVIRONMENT_BLOCKED"
        assert status["available"] is False
        assert status["reason"]  # honest reason, never silent skip


def test_rrf_fuse_prefers_consensus() -> None:
    rankings = [
        ["a", "b", "c"],
        ["a", "c", "d"],
        ["b", "a", "e"],
    ]
    fused = rrf_fuse(rankings, k=60)
    assert fused[0] == "a"


def test_metrics_hand_computed() -> None:
    import math

    retrieved = ["e1", "e4", "e2"]
    relevant = {"e1", "e2"}
    assert precision_at_k(retrieved, relevant, k=3) == pytest.approx(2 / 3)
    assert recall_at_k(retrieved, relevant, k=3) == pytest.approx(1.0)
    assert mrr(retrieved, relevant) == pytest.approx(1.0)
    dcg = 1 / math.log2(2) + 0 + 1 / math.log2(4)
    idcg = 1 / math.log2(2) + 1 / math.log2(3)
    assert ndcg_at_k(retrieved, relevant, k=3) == pytest.approx(dcg / idcg)


def test_full_evaluation_same_queries_same_judgments(tmp_path: Path) -> None:
    db = build_sqlite_copy(tmp_path / "copy.db")
    result = run_hybrid_evaluation(
        db_path=db,
        corpus=CORPUS,
        queries=QUERIES,
        k=3,
    )
    assert result["queries"] == [q.query for q in QUERIES]
    per_arm = result["arms"]
    assert {"like", "fts5", "bm25", "hash_embedding", "pg_fts", "pgvector"} <= set(per_arm)
    for name in ("like", "fts5", "bm25", "hash_embedding"):
        arm_result = per_arm[name]
        assert arm_result["status"] == "EXECUTED"
        assert len(arm_result["per_query"]) == len(QUERIES)
        for qres in arm_result["per_query"]:
            assert 0.0 <= qres["precision_at_k"] <= 1.0
            assert 0.0 <= qres["recall_at_k"] <= 1.0
            assert 0.0 <= qres["ndcg_at_k"] <= 1.0
    for name in ("pg_fts", "pgvector"):
        assert per_arm[name]["status"] == "ENVIRONMENT_BLOCKED"
    # Ground truth judgments identical across executed arms.
    judgments = {
        name: [q["relevant_ids"] for q in per_arm[name]["per_query"]]
        for name in ("like", "fts5", "bm25", "hash_embedding")
    }
    assert (
        judgments["like"] == judgments["fts5"] == judgments["bm25"] == judgments["hash_embedding"]
    )
