"""
universal_graphrag/mcp_server.py
================================
FastMCP Stdio Server exposing 10 universal GraphRAG & Corpus Curation tools
directly to AGY (Antigravity), Claude Desktop, Cursor, and OpenCode.
"""
from __future__ import annotations

import json
import os
import sys
from typing import Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer

from universal_graphrag.engine import UniversalGraphRAGEngine  # noqa: E402

DEFAULT_DB = os.environ.get(
    "UNIVERSAL_GRAPHRAG_DB",
    os.path.join(ROOT, "data", "universal_knowledge.db"),
)
DEFAULT_PROFILE = os.environ.get("UNIVERSAL_GRAPHRAG_PROFILE", "general_software")

mcp = MCPServer("universal_graphrag")
_ENGINES: Dict[str, UniversalGraphRAGEngine] = {}


def _get_engine(db_path: Optional[str] = None, profile: Optional[str] = None) -> UniversalGraphRAGEngine:
    db = os.path.abspath(db_path or DEFAULT_DB)
    prof = profile or DEFAULT_PROFILE
    key = f"{db}::{prof}"
    if key not in _ENGINES:
        _ENGINES[key] = UniversalGraphRAGEngine(db, profile=prof)
    return _ENGINES[key]


def close_all_engines() -> None:
    """Close all cached engine connections."""
    for eng in _ENGINES.values():
        eng.close()
    _ENGINES.clear()


def _j(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)


@mcp.tool()
def graphrag_context(
    question: str,
    k: int = 8,
    db_path: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """PRIMARY TOOL: Retrieve a 5-Layer Verifiable Evidence Pack (Entities, Co-occurrence, Multi-Hop Paths,
    BM25+RRF Document Passages, and Reconciled Spreadsheet Formula Rows) for any domain question."""
    return _get_engine(db_path, profile).context(question, k=k)["markdown"]


@mcp.tool()
def graphrag_search(
    query: str,
    k: int = 8,
    db_path: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """Hybrid BM25 + Weighted RRF full-text & entity-linked search across all ingested documents and code."""
    hits = _get_engine(db_path, profile).docs.search(query, k=k)
    return _j(hits)


@mcp.tool()
def graphrag_entity(
    name: str,
    max_hops: int = 2,
    db_path: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """Inspect an entity node card, co-occurring entities, semantic relations, and multi-hop graph paths."""
    eng = _get_engine(db_path, profile)
    card = eng.docs.entity_card(name)
    card["multi_hop_paths"] = eng.docs.multi_hop_neighbors(name, max_hops=max_hops)
    return _j(card)


@mcp.tool()
def graphrag_enrich(
    source_entity: str,
    target_entity: str,
    relation_type: str,
    description: str = "",
    weight: float = 1.0,
    db_path: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """Add or update a verified semantic relation edge between two entities in the Knowledge Graph."""
    eng = _get_engine(db_path, profile)
    eng.docs.upsert_relation(source_entity, target_entity, relation_type, weight=weight, description=description)
    return _j({"status": "enriched", "source": source_entity, "relation": relation_type, "target": target_entity})


@mcp.tool()
def graphrag_scan_corpus(
    folder_path: str,
    profile: str = "general_software",
    category: str = "01_corpus",
    max_depth: int = 10,
    auto_ingest_tier1: bool = True,
    db_path: Optional[str] = None,
) -> str:
    """Scan a directory tree, filter out noise, curate files into 3 AI Training Tiers, and optionally auto-ingest Tier 1 into GraphRAG."""
    eng = _get_engine(db_path, profile)
    res = eng.scan_and_curate(
        [{"category": category, "path": folder_path, "max_depth": max_depth}],
        auto_ingest_tier1=auto_ingest_tier1,
    )
    return _j(res)


@mcp.tool()
def graphrag_query_corpus(
    keyword: Optional[str] = None,
    ai_tier: Optional[str] = None,
    task_domain: Optional[str] = None,
    limit: int = 20,
    db_path: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """Query curated training corpus assets by keyword, AI Tier (tier1_gold_text_tabular, tier2_domain_binary_ground_truth, tier3_reference_archive_media), or task domain."""
    eng = _get_engine(db_path, profile)
    return _j(eng.query_corpus(keyword=keyword, ai_tier=ai_tier, task_domain=task_domain, limit=limit))


@mcp.tool()
def graphrag_ingest_document(
    path: str,
    category: str = "general",
    task_domain: str = "general",
    db_path: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """Ingest a document (.md, .txt, .docx, .py, .sql, .json) or directory into Document GraphRAG."""
    eng = _get_engine(db_path, profile)
    if os.path.isdir(path):
        return _j(eng.docs.ingest_directory(path))
    return _j(eng.ingest_document(path, category=category, task_domain=task_domain))


@mcp.tool()
def graphrag_ingest_workbook(
    xlsx_path: str,
    db_path: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """Ingest an Excel workbook (.xlsx), evaluate & reconcile 100% of formulas, build cell/row provenance graph, and audit anomalies (SUM_OVER_SUBTOTAL, mismatches)."""
    eng = _get_engine(db_path, profile)
    return _j(eng.ingest_workbook(xlsx_path))


@mcp.tool()
def graphrag_export_training(
    output_jsonl_path: str,
    output_guide_md_path: Optional[str] = None,
    max_samples: int = 500,
    db_path: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """Export verified SFT training dataset (.jsonl) and auto-generate DOMAIN_CORPUS_GUIDE.md for AGY."""
    eng = _get_engine(db_path, profile)
    res = eng.export_sft_jsonl(output_jsonl_path, max_samples=max_samples)
    if output_guide_md_path:
        eng.generate_guide(output_guide_md_path)
        res["guide_md"] = os.path.abspath(output_guide_md_path)
    return _j(res)


@mcp.tool()
def graphrag_status(
    db_path: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """Return full status and row counts across Corpus, Document GraphRAG, and Tabular Sheet GraphRAG."""
    return _j(_get_engine(db_path, profile).status())


if __name__ == "__main__":
    mcp.run(transport="stdio")
