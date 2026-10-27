"""
universal_graphrag/engine.py
============================
Unified Facade combining all refactored Core Modules:
  - Pillar 1: CorpusIndexer (Multi-folder scanner, Incremental Sync `ingest_state`, 3-Tier AI Training Curation)
  - Pillar 2A: DocGraphEngine + DocumentParser (ParagraphSemanticChunking, FTS5 BM25 + fts5vocab IDF + Weighted RRF + Temporal KG + Multi-Hop CTE)
  - Pillar 2B: SheetGraphEngine + FormulaEvaluator + TabularRuleAuditor (100% Formula Reconciliation, Cell/Row Provenance, Configurable Rule Audits)
  - Pillar 3: CorpusAndGraphExporter + EvalHarness + WebServer (DOMAIN_CORPUS_GUIDE.md, SFT JSONL, Recall@K & A/B Evaluation)
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

from .corpus_indexer import CorpusIndexer, load_domain_profile
from .doc_graph import DocGraphEngine
from .eval_harness import benchmark_sqlite_latency, evaluate_recall_at_k
from .exporter import CorpusAndGraphExporter
from .kernel import connect_db
from .rule_auditor import TabularRuleAuditor
from .sheet_graph import SheetGraphEngine


class UniversalGraphRAGEngine:
    """Single entry-point for AGY Agents to scan corpora, build GraphRAG, reconcile/audit sheets, evaluate Recall@K, and retrieve evidence."""

    def __init__(self, db_path: str, profile: str | Dict[str, Any] = "general_software"):
        self.db_path = os.path.abspath(db_path)
        self.profile = load_domain_profile(profile) if isinstance(profile, str) else profile
        self.con = connect_db(self.db_path)
        self.corpus = CorpusIndexer(self.db_path, self.profile, con=self.con)
        self.docs = DocGraphEngine(self.db_path, self.profile, con=self.con)
        self.sheets = SheetGraphEngine(self.db_path, con=self.con)
        self.auditor = TabularRuleAuditor(self.db_path, con=self.con)
        self.exporter = CorpusAndGraphExporter(self.db_path, self.profile, con=self.con)

    def close(self) -> None:
        """Close the underlying SQLite connection cleanly."""
        if getattr(self, "con", None) is not None:
            try:
                self.con.close()
            except Exception:
                pass
            self.con = None

    def __enter__(self) -> "UniversalGraphRAGEngine":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    # ------------------------------------------------------------------ Pillar 1: Corpus & Incremental Sync
    def scan_and_curate(
        self,
        targets: List[Dict[str, Any]],
        manifest_out: Optional[str] = None,
        clear_existing: bool = False,
        auto_ingest_tier1: bool = False,
        max_auto_ingest_docs: int = 200,
    ) -> Dict[str, Any]:
        """Scan folders with incremental sync, curate into 3 AI Tiers, and optionally auto-ingest Tier 1 into GraphRAG."""
        summary = self.corpus.scan_and_curate(targets, manifest_out=manifest_out, clear_existing=clear_existing)
        if auto_ingest_tier1:
            t1_assets = self.corpus.query_corpus(ai_tier="tier1_gold_text_tabular", limit=max_auto_ingest_docs)
            docs_ingested = 0
            sheets_ingested = 0
            for asset in t1_assets:
                ext = asset["file_ext"].lower()
                path = asset["abs_path"]
                if ext in {".md", ".txt", ".py", ".rst", ".docx", ".sql", ".json"}:
                    res = self.docs.ingest_document(path, category=asset["category"], task_domain=asset["task_domain"])
                    if res.get("status") == "ingested":
                        docs_ingested += 1
                elif ext in {".xlsx", ".xlsm"}:
                    try:
                        self.sheets.ingest_workbook(path)
                        sheets_ingested += 1
                    except Exception:
                        pass
            summary["auto_ingested"] = {"documents": docs_ingested, "workbooks": sheets_ingested}
        return summary

    def query_corpus(self, **kwargs) -> List[Dict[str, Any]]:
        return self.corpus.query_corpus(**kwargs)

    # ------------------------------------------------------------------ Pillar 2: Hybrid GraphRAG & Rule Audit
    def ingest_document(self, path: str, **kwargs) -> Dict[str, Any]:
        return self.docs.ingest_document(path, **kwargs)

    def ingest_workbook(self, xlsx_path: str, **kwargs) -> Dict[str, Any]:
        return self.sheets.ingest_workbook(xlsx_path, **kwargs)

    def audit_workbook(self, file_id: Optional[int] = None, rules_config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Run deterministic structural & mathematical rule audit on an ingested workbook."""
        default_rules = self.profile.get("tabular_audit_rules", {})
        merged_rules = {**default_rules, **(rules_config or {})}
        return self.auditor.run_audit(file_id=file_id, rules_config=merged_rules)

    def context(self, question: str, k: int = 8) -> Dict[str, Any]:
        """Unified Hybrid Evidence Pack combining Document GraphRAG AND Tabular Sheet GraphRAG."""
        t0 = time.perf_counter()
        doc_pack = self.docs.context(question, k=k)
        sheet_hits = self.sheets.search_rows(question, limit=min(k, 8))
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

        md_lines = [doc_pack["markdown"]]
        if sheet_hits:
            md_lines.append("\n## Layer 5: Tabular Spreadsheet & Formula Provenance Hits")
            for sh in sheet_hits:
                f_str = ", ".join(f"{col}={val}" for col, val in sh["formulas"].items()) or "literal"
                md_lines.append(
                    f"- **[{sh['sheet']}!Row {sh['row']}]** ({sh['section_label']}): {sh['description']} "
                    f"| Total=`{sh['total_val']}` | Formulas: `{f_str}`"
                )
                for edge in sh["outgoing_edges"][:5]:
                    md_lines.append(
                        f"  - Provenance Edge `{edge['relation']}` via `{edge['via_coord']}` → `{edge['dst_sheet']}!Row {edge['dst_row']}`"
                    )

        doc_pack["sheet_hits"] = sheet_hits
        doc_pack["retrieval_ms"] = elapsed_ms
        doc_pack["markdown"] = "\n".join(md_lines)
        return doc_pack

    # ------------------------------------------------------------------ Pillar 3: Evaluation, Exporters & Status
    def evaluate_retrieval(self, gold_items: List[Dict[str, Any]], k: int = 10) -> Dict[str, Any]:
        """Run Recall@K and A/B comparison (Hybrid Graph+RRF vs Pure FTS5 BM25)."""
        return evaluate_recall_at_k(self.docs, gold_items, k=k)

    def benchmark_latency(self, n_iterations: int = 200) -> Dict[str, Any]:
        """Measure sub-millisecond SQLite Graph latency."""
        return benchmark_sqlite_latency(self.docs, n_iterations=n_iterations)

    def generate_guide(self, output_md_path: Optional[str] = None) -> str:
        return self.exporter.generate_corpus_guide_markdown(output_md_path)

    def export_sft_jsonl(self, output_jsonl_path: str, max_samples: int = 500) -> Dict[str, Any]:
        return self.exporter.export_sft_jsonl(output_jsonl_path, max_samples=max_samples)

    def status(self) -> Dict[str, Any]:
        """Return full health and row count telemetry across all unified tables."""
        cur = self.con.cursor()
        return {
            "db_path": self.db_path,
            "domain_id": self.profile.get("domain_id", "general"),
            "corpus_total_files": cur.execute("SELECT COUNT(*) FROM ai_training_corpus").fetchone()[0],
            "corpus_clean_assets": cur.execute("SELECT COUNT(*) FROM ai_training_corpus WHERE is_clean_asset = 1").fetchone()[0],
            "ingest_state_tracked": cur.execute("SELECT COUNT(*) FROM ingest_state WHERE status = 'active'").fetchone()[0],
            "doc_sources": cur.execute("SELECT COUNT(*) FROM doc_source").fetchone()[0],
            "doc_chunks_fts": cur.execute("SELECT COUNT(*) FROM kg_text_fts").fetchone()[0],
            "kg_nodes": cur.execute("SELECT COUNT(*) FROM kg_nodes").fetchone()[0],
            "kg_edges": cur.execute("SELECT COUNT(*) FROM kg_edges").fetchone()[0],
            "kg_states": cur.execute("SELECT COUNT(*) FROM kg_states").fetchone()[0],
            "kg_axioms": cur.execute("SELECT COUNT(*) FROM kg_axioms").fetchone()[0],
            "sheet_files": cur.execute("SELECT COUNT(*) FROM sheet_file").fetchone()[0],
            "sheet_cells": cur.execute("SELECT COUNT(*) FROM sheet_cell").fetchone()[0],
            "sheet_rows": cur.execute("SELECT COUNT(*) FROM sheet_row").fetchone()[0],
            "sheet_edges": cur.execute("SELECT COUNT(*) FROM sheet_edge").fetchone()[0],
            "sheet_audit_flags": cur.execute("SELECT COUNT(*) FROM sheet_audit_flag").fetchone()[0],
        }
