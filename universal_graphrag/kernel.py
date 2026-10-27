"""
universal_graphrag/kernel.py
============================
High-Performance SQLite Kernel (WAL + 256MB MMAP + FTS5 + fts5vocab + Recursive CTE).
Refactored from:
  - `trach_nhat_master_graph.py` & `trach_nhat_memory.py` (WAL/mmap pragmas, FTS5 unicode61, fts5vocab IDF, temporal states, axioms)
  - `simple-graph/sql/*.sql` (Parameterized node/edge CRUD and inbound/outbound CTE graph traversal)
  - `lightrag/kg/file_fingerprint.py` (`ingest_state` incremental mtime + sha256 synchronization)
  - `aec_graphrag/ingest/ctc_takeoff.py` (Tabular cell/row/edge provenance & audit flags)
"""
from __future__ import annotations

import os
import re
import sqlite3
import unicodedata
from typing import Any, Dict, List, Optional

STOPWORDS_VI_EN = {
    "la", "va", "cua", "co", "khong", "nao", "gi", "the", "nhu", "o", "trong", "cho", "voi", "mot", "nhung",
    "cac", "duoc", "da", "se", "khi", "ai", "sao", "tai", "vi", "bi", "den", "tu", "ra", "vao", "len", "xuong",
    "hay", "hoac", "thi", "ma", "nay", "do", "kia", "ay", "no", "de", "di", "lai", "rat", "cung", "con", "nhieu",
    "bao", "chuong", "truyen", "biet", "hoi", "ve", "nguoi", "ten", "gia", "tri", "y", "han", "nang", "ta", "minh",
    "ho", "chung", "bon", "lam", "gap", "luc", "sau", "truoc", "nhat", "dau", "cuoi", "tung", "nhau", "dieu", "viec",
    "cach", "vay", "the", "is", "are", "was", "were", "in", "on", "at", "to", "for", "of", "and", "or", "with", "by",
    "from", "as", "an", "a", "how", "what", "which", "who", "whom", "this", "that", "these", "those",
}

UNIFIED_SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA mmap_size = 268435456;
PRAGMA cache_size = -64000;
PRAGMA temp_store = MEMORY;
PRAGMA foreign_keys = ON;

-- =========================================================================
-- PILLAR 1: UNIVERSAL CORPUS INDEX, INCREMENTAL SYNC & 3-TIER AI CURATION
-- =========================================================================
CREATE TABLE IF NOT EXISTS ingest_state (
    abs_path TEXT PRIMARY KEY,
    file_size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    sha256 TEXT,
    status TEXT DEFAULT 'active', -- active | deleted | error
    last_synced_at TEXT
);

CREATE TABLE IF NOT EXISTS raw_corpus_index (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT,
    root_path TEXT,
    relative_path TEXT,
    abs_path TEXT UNIQUE,
    file_name TEXT,
    file_ext TEXT,
    file_size INTEGER,
    is_dir INTEGER DEFAULT 0,
    mtime REAL,
    tags TEXT
);

CREATE TABLE IF NOT EXISTS ai_training_corpus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    original_id INTEGER,
    domain_id TEXT DEFAULT 'general',
    category TEXT,
    relative_path TEXT,
    abs_path TEXT UNIQUE,
    file_name TEXT,
    file_ext TEXT,
    file_size INTEGER,
    ai_tier TEXT,
    task_domain TEXT,
    fine_tune_purpose TEXT,
    is_clean_asset INTEGER DEFAULT 1
);

CREATE INDEX IF NOT EXISTS idx_corpus_tier_domain ON ai_training_corpus(ai_tier, task_domain, is_clean_asset);
CREATE INDEX IF NOT EXISTS idx_corpus_ext ON ai_training_corpus(file_ext);

-- =========================================================================
-- PILLAR 2A: TEXT & DOCUMENT GRAPHRAG (FTS5 + fts5vocab + TEMPORAL KG)
-- =========================================================================
CREATE TABLE IF NOT EXISTS doc_source (
    doc_id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT UNIQUE,
    title TEXT,
    category TEXT,
    task_domain TEXT,
    sha256 TEXT,
    size INTEGER DEFAULT 0,
    mtime REAL DEFAULT 0.0,
    chunk_count INTEGER DEFAULT 0,
    ingested_at TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS kg_text_fts USING fts5(
    doc_id UNINDEXED,
    section_no UNINDEXED,
    title,
    chunk_no UNINDEXED,
    content,
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE VIRTUAL TABLE IF NOT EXISTS kg_text_vocab USING fts5vocab(kg_text_fts, 'row');

CREATE TABLE IF NOT EXISTS kg_nodes (
    node_id INTEGER PRIMARY KEY AUTOINCREMENT,
    node_type TEXT NOT NULL DEFAULT 'ENTITY',
    name TEXT NOT NULL UNIQUE,
    alias TEXT,
    first_doc_id INTEGER DEFAULT 1,
    first_section INTEGER DEFAULT 1,
    metadata TEXT,
    source TEXT DEFAULT 'auto'
);

CREATE TABLE IF NOT EXISTS kg_mentions (
    node_id INTEGER NOT NULL,
    doc_id INTEGER NOT NULL,
    section_no INTEGER NOT NULL DEFAULT 1,
    count INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (node_id, doc_id, section_no),
    FOREIGN KEY(node_id) REFERENCES kg_nodes(node_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS kg_edges (
    edge_id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_node_id INTEGER NOT NULL,
    target_node_id INTEGER NOT NULL,
    relation_type TEXT NOT NULL,
    doc_id INTEGER DEFAULT 1,
    section_no INTEGER DEFAULT 1,
    end_section INTEGER,
    weight REAL DEFAULT 1.0,
    metadata TEXT,
    source TEXT DEFAULT 'auto',
    UNIQUE(source_node_id, target_node_id, relation_type),
    FOREIGN KEY(source_node_id) REFERENCES kg_nodes(node_id) ON DELETE CASCADE,
    FOREIGN KEY(target_node_id) REFERENCES kg_nodes(node_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS kg_states (
    state_id INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id INTEGER NOT NULL,
    state_type TEXT NOT NULL,
    state_value TEXT NOT NULL,
    doc_id INTEGER DEFAULT 1,
    section_start INTEGER NOT NULL DEFAULT 1,
    section_end INTEGER,
    description TEXT,
    source TEXT DEFAULT 'auto',
    FOREIGN KEY(node_id) REFERENCES kg_nodes(node_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS kg_axioms (
    axiom_id TEXT PRIMARY KEY,
    domain_scope TEXT NOT NULL,
    title TEXT NOT NULL,
    rule_condition TEXT NOT NULL,
    inference_action TEXT NOT NULL,
    citation_doc_id INTEGER DEFAULT 1,
    citation_section INTEGER DEFAULT 1,
    description TEXT
);

CREATE TABLE IF NOT EXISTS kg_episodes (
    ep_id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL DEFAULT 1,
    start_section INTEGER NOT NULL,
    end_section INTEGER NOT NULL,
    title TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kg_hier_summaries (
    level TEXT NOT NULL,
    ref INTEGER NOT NULL,
    doc_id INTEGER DEFAULT 1,
    start_section INTEGER DEFAULT 1,
    end_section INTEGER DEFAULT 1,
    title TEXT,
    summary TEXT,
    source TEXT DEFAULT 'agy',
    PRIMARY KEY (level, ref)
);

CREATE VIRTUAL TABLE IF NOT EXISTS kg_summary_fts USING fts5(
    content,
    level UNINDEXED,
    ref UNINDEXED,
    doc_id UNINDEXED,
    start_sec UNINDEXED,
    end_sec UNINDEXED,
    title,
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE INDEX IF NOT EXISTS idx_kg_nodes_type_name ON kg_nodes(node_type, name);
CREATE INDEX IF NOT EXISTS idx_kg_mentions_doc ON kg_mentions(doc_id, section_no, node_id);
CREATE INDEX IF NOT EXISTS idx_kg_edges_src ON kg_edges(source_node_id, relation_type, weight DESC);
CREATE INDEX IF NOT EXISTS idx_kg_edges_tgt ON kg_edges(target_node_id, relation_type);
CREATE INDEX IF NOT EXISTS idx_kg_states_temporal ON kg_states(node_id, section_start, section_end);

-- =========================================================================
-- PILLAR 2B: TABULAR & FORMULA PROVENANCE GRAPHRAG
-- =========================================================================
CREATE TABLE IF NOT EXISTS sheet_file (
    file_id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT UNIQUE,
    sha256 TEXT,
    size INTEGER,
    mtime REAL,
    formulas_total INTEGER DEFAULT 0,
    formulas_matched INTEGER DEFAULT 0,
    formula_match_rate REAL DEFAULT 1.0,
    summary_json TEXT,
    ingested_at TEXT
);

CREATE TABLE IF NOT EXISTS sheet_cell (
    file_id INTEGER,
    sheet TEXT,
    coord TEXT,
    row INTEGER,
    col TEXT,
    formula TEXT,
    cached TEXT,
    recomputed TEXT,
    status TEXT,
    PRIMARY KEY(file_id, sheet, coord)
);

CREATE TABLE IF NOT EXISTS sheet_row (
    file_id INTEGER,
    sheet TEXT,
    row INTEGER,
    section_label TEXT,
    group_label TEXT,
    description TEXT,
    unit TEXT,
    numeric_values_json TEXT,
    formulas_json TEXT,
    total_val REAL,
    metadata_json TEXT,
    PRIMARY KEY(file_id, sheet, row)
);

CREATE TABLE IF NOT EXISTS sheet_edge (
    file_id INTEGER,
    src_sheet TEXT,
    src_row INTEGER,
    dst_sheet TEXT,
    dst_row INTEGER,
    relation TEXT,
    via_coord TEXT,
    formula TEXT,
    PRIMARY KEY(file_id, src_sheet, src_row, dst_sheet, dst_row, via_coord)
);

CREATE VIRTUAL TABLE IF NOT EXISTS sheet_fts USING fts5(
    file_id UNINDEXED,
    sheet UNINDEXED,
    row UNINDEXED,
    section_label,
    group_label,
    description,
    formulas_text,
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS sheet_audit_flag (
    flag_id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER,
    rule_id TEXT,
    severity TEXT,
    sheet TEXT,
    row INTEGER DEFAULT 0,
    coord TEXT,
    message TEXT,
    details_json TEXT
);
"""


def fold(s: str) -> str:
    """Accent-insensitive folding for Vietnamese & multilingual text matching."""
    s = unicodedata.normalize("NFD", (s or "").replace("đ", "d").replace("Đ", "D"))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn").lower()
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s)).strip()


fold_text = fold


def vfold(s: str) -> str:
    """Matches SQLite FTS5 `unicode61 remove_diacritics 2` normalization (strips combining marks, keeps 'đ')."""
    s = unicodedata.normalize("NFD", (s or "").lower())
    return unicodedata.normalize("NFC", "".join(ch for ch in s if unicodedata.category(ch) != "Mn")).strip()


vfold_fts = vfold


def fts_phrase(s: str) -> str:
    """Safely quote a token or phrase for SQLite FTS5 MATCH queries."""
    return '"' + re.sub(r'["]', " ", s or "").strip() + '"'


def connect_db(db_path: str) -> sqlite3.Connection:
    """Connect to the Unified GraphRAG SQLite database and initialize schema + high-speed pragmas."""
    os.makedirs(os.path.dirname(os.path.abspath(db_path)) or ".", exist_ok=True)
    con = sqlite3.connect(db_path, timeout=30.0, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.executescript(UNIFIED_SCHEMA)
    return con


# ---------------------------------------------------------------------------
# Refactored Graph Primitives from `simple-graph/sql/*.sql`
# ---------------------------------------------------------------------------
def sql_search_edges_outbound(con: sqlite3.Connection, node_id: int, relation_type: Optional[str] = None) -> List[Dict[str, Any]]:
    """Outbound edge lookup (`simple-graph/sql/search-edges-outbound.sql`)."""
    if relation_type:
        rows = con.execute(
            "SELECT e.edge_id, e.source_node_id, e.target_node_id, n.name AS target_name, n.node_type AS target_type, "
            "e.relation_type, e.weight, e.metadata FROM kg_edges e JOIN kg_nodes n ON n.node_id = e.target_node_id "
            "WHERE e.source_node_id = ? AND e.relation_type = ? ORDER BY e.weight DESC",
            (node_id, relation_type),
        ).fetchall()
    else:
        rows = con.execute(
            "SELECT e.edge_id, e.source_node_id, e.target_node_id, n.name AS target_name, n.node_type AS target_type, "
            "e.relation_type, e.weight, e.metadata FROM kg_edges e JOIN kg_nodes n ON n.node_id = e.target_node_id "
            "WHERE e.source_node_id = ? ORDER BY e.weight DESC",
            (node_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def sql_search_edges_inbound(con: sqlite3.Connection, node_id: int, relation_type: Optional[str] = None) -> List[Dict[str, Any]]:
    """Inbound edge lookup (`simple-graph/sql/search-edges-inbound.sql`)."""
    if relation_type:
        rows = con.execute(
            "SELECT e.edge_id, e.source_node_id, n.name AS source_name, n.node_type AS source_type, e.target_node_id, "
            "e.relation_type, e.weight, e.metadata FROM kg_edges e JOIN kg_nodes n ON n.node_id = e.source_node_id "
            "WHERE e.target_node_id = ? AND e.relation_type = ? ORDER BY e.weight DESC",
            (node_id, relation_type),
        ).fetchall()
    else:
        rows = con.execute(
            "SELECT e.edge_id, e.source_node_id, n.name AS source_name, n.node_type AS source_type, e.target_node_id, "
            "e.relation_type, e.weight, e.metadata FROM kg_edges e JOIN kg_nodes n ON n.node_id = e.source_node_id "
            "WHERE e.target_node_id = ? ORDER BY e.weight DESC",
            (node_id,),
        ).fetchall()
    return [dict(r) for r in rows]
