"""
universal_graphrag
==================
Universal Domain-Agnostic GraphRAG, Tabular Formula Provenance & 3-Tier AI Training Corpus Engine.
Refactored from proven production modules (`aec_graphrag`, `novel_graph_memory_engine`, `aec_corpus_indexer`)
and reference architectures (`simple-graph`, `PlotPilot`, `lightrag`, `docling`).
"""
from .corpus_indexer import CorpusIndexer, load_domain_profile
from .doc_graph import DocGraphEngine, capital_runs
from .document_parser import (
    SemanticBlock,
    SemanticChunk,
    parse_document_to_chunks,
    parse_docx_structured,
    parse_text_or_markdown_structured,
    semantic_chunk_blocks,
)
from .engine import UniversalGraphRAGEngine
from .eval_harness import benchmark_sqlite_latency, evaluate_recall_at_k
from .exporter import CorpusAndGraphExporter
from .formula_eval import CircularRef, FormulaEvaluator, UnsupportedFormula, parse_ref
from .kernel import connect_db, fold, fts_phrase, sql_search_edges_inbound, sql_search_edges_outbound, vfold
from .rule_auditor import TabularRuleAuditor
from .sheet_graph import SheetGraphEngine
from .web_server import serve_graphrag_http

__all__ = [
    "UniversalGraphRAGEngine",
    "CorpusIndexer",
    "load_domain_profile",
    "DocGraphEngine",
    "capital_runs",
    "SemanticBlock",
    "SemanticChunk",
    "parse_document_to_chunks",
    "parse_docx_structured",
    "parse_text_or_markdown_structured",
    "semantic_chunk_blocks",
    "SheetGraphEngine",
    "TabularRuleAuditor",
    "FormulaEvaluator",
    "CircularRef",
    "UnsupportedFormula",
    "parse_ref",
    "CorpusAndGraphExporter",
    "evaluate_recall_at_k",
    "benchmark_sqlite_latency",
    "serve_graphrag_http",
    "connect_db",
    "fold",
    "vfold",
    "fts_phrase",
    "sql_search_edges_inbound",
    "sql_search_edges_outbound",
]
