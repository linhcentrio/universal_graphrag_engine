"""
universal_graphrag/eval_harness.py
==================================
Domain-Agnostic Retrieval Evaluation (Recall@K & A/B Graph vs FTS) + SQLite Latency Benchmark.
Refactored from:
  - `novel_graph_memory_engine/eval/eval_retrieval.py` (Recall@K with exact & ±1 section tolerance)
  - `trach_nhat_master_graph.py` (`benchmark_latency` sub-millisecond verification)
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Set

from .doc_graph import DocGraphEngine
from .kernel import fold, fts_phrase, STOPWORDS_VI_EN
import re


def _pure_fts_baseline(docs: DocGraphEngine, question: str, k: int = 10) -> List[Dict[str, Any]]:
    """Baseline single-plan FTS5 BM25 query without Entity Linking or Multi-Plan RRF."""
    toks = [t for t in re.findall(r"[^\W\d_]+", question, flags=re.UNICODE) if fold(t) not in STOPWORDS_VI_EN and len(t) > 1]
    if not toks:
        return []
    expr = " OR ".join(fts_phrase(t) for t in list(dict.fromkeys(toks))[:8])
    rows = docs._fts_query(expr, k)
    return [{"doc_id": r["doc_id"], "section_no": r["section_no"], "chunk_no": r["chunk_no"]} for r in rows]


def evaluate_recall_at_k(
    docs: DocGraphEngine,
    gold_items: List[Dict[str, Any]],
    k: int = 10,
) -> Dict[str, Any]:
    """
    Evaluate `Recall@K` on a gold evaluation set and run A/B comparison:
      - `baseline_fts`: Pure FTS5 BM25 without entity graph or RRF
      - `hybrid_graph_rrf`: Full Entity-Linked Multi-Plan BM25 + Weighted RRF

    Each item in `gold_items`:
      `{"id": 1, "question": "...", "gold_doc_ids": [1], "gold_sections": [2], "expected_keywords": ["..."]}`
    """
    t0 = time.perf_counter()
    fts_hits = 0
    hybrid_hits = 0
    hybrid_tol1_hits = 0
    details = []

    for item in gold_items:
        q = item["question"]
        gold_docs: Set[int] = set(item.get("gold_doc_ids", []))
        gold_secs: Set[int] = set(item.get("gold_sections", []))
        exp_kws: List[str] = [kw.lower() for kw in item.get("expected_keywords", [])]

        base_res = _pure_fts_baseline(docs, q, k=k)
        hyb_res = docs.search(q, k=k)

        def is_hit(passages: List[Dict[str, Any]], tol: int = 0) -> bool:
            for p in passages:
                doc_ok = (not gold_docs) or (p["doc_id"] in gold_docs)
                sec_ok = (not gold_secs) or any(abs(int(p["section_no"]) - gs) <= tol for gs in gold_secs)
                kw_ok = (not exp_kws) or any(kw in (p.get("text", "") or "").lower() for kw in exp_kws)
                if doc_ok and sec_ok and kw_ok:
                    return True
            return False

        b_ok = is_hit(base_res, tol=0)
        h_ok = is_hit(hyb_res, tol=0)
        h_tol_ok = is_hit(hyb_res, tol=1)

        if b_ok:
            fts_hits += 1
        if h_ok:
            hybrid_hits += 1
        if h_tol_ok:
            hybrid_tol1_hits += 1

        details.append({
            "id": item.get("id"),
            "question": q,
            "baseline_fts_hit": b_ok,
            "hybrid_graph_hit": h_ok,
            "hybrid_tol1_hit": h_tol_ok,
        })

    n = max(1, len(gold_items))
    elapsed = round(time.perf_counter() - t0, 3)
    return {
        "total_questions": len(gold_items),
        "k": k,
        "baseline_fts_recall": round(fts_hits / n, 4),
        "hybrid_graph_rrf_recall": round(hybrid_hits / n, 4),
        "hybrid_tol1_recall": round(hybrid_tol1_hits / n, 4),
        "ab_gain_points": round((hybrid_hits - fts_hits) * 100.0 / n, 2),
        "elapsed_seconds": elapsed,
        "details": details,
    }


def benchmark_sqlite_latency(docs: DocGraphEngine, n_iterations: int = 200) -> Dict[str, Any]:
    """Measure sub-millisecond latency of Entity Snapshot and Recursive CTE Multi-Hop queries."""
    row = docs.con.execute("SELECT name FROM kg_nodes LIMIT 1").fetchone()
    target_name = row["name"] if row else "Unknown"

    # Warm-up
    docs.get_entity_snapshot(target_name, 10)
    docs.multi_hop_neighbors(target_name, max_hops=2)

    t0 = time.perf_counter()
    for i in range(n_iterations):
        docs.get_entity_snapshot(target_name, 1 + (i % 50))
    snap_sec = max(1e-9, time.perf_counter() - t0)
    avg_snap_ms = (snap_sec / n_iterations) * 1000.0

    t1 = time.perf_counter()
    for _ in range(n_iterations):
        docs.multi_hop_neighbors(target_name, max_hops=2)
    hop_sec = max(1e-9, time.perf_counter() - t1)
    avg_hop_ms = (hop_sec / n_iterations) * 1000.0

    return {
        "n_iterations": n_iterations,
        "target_entity": target_name,
        "snapshot_query_avg_ms": round(avg_snap_ms, 4),
        "multi_hop_cte_avg_ms": round(avg_hop_ms, 4),
        "throughput_qps": int(n_iterations / snap_sec),
        "verdict": "PASS (< 2.0ms)" if avg_snap_ms < 2.0 and avg_hop_ms < 2.0 else "SUB-OPTIMAL",
    }
