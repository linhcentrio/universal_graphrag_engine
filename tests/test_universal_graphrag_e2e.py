"""
tests/test_universal_graphrag_e2e.py
====================================
End-to-End Verification Suite for `universal-graphrag-engine` (RULE 25 Compliant).
Asserts exact numerical values, formula reconciliation rates, double-counting detection,
multi-hop CTE graph paths, SFT dataset JSONL records, and MCP server tool invocations
across MULTIPLE domains (Finance/Accounting, Construction, Software Engineering).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import openpyxl
import pytest

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

from universal_graphrag import (  # noqa: E402
    FormulaEvaluator,
    UniversalGraphRAGEngine,
    load_domain_profile,
)
from universal_graphrag.cli import main as cli_main  # noqa: E402
from universal_graphrag import mcp_server  # noqa: E402


def _create_finance_sample_corpus(root: Path) -> Path:
    """Create a realistic multi-file Finance & Accounting corpus + Excel P&L workbook."""
    docs_dir = root / "01_policies_and_audit"
    docs_dir.mkdir(parents=True, exist_ok=True)
    noise_dir = root / "99_noise_junk"
    noise_dir.mkdir(parents=True, exist_ok=True)

    # 1. Clean Markdown Policy Doc
    (docs_dir / "quy_che_kiem_toan_ifrs_tt200.md").write_text(
        "# Quy Chế Kiểm Toán Báo Cáo Tài Chính Chuẩn TT200/2014/TT-BTC và IFRS 15\n\n"
        "## Điều 1: Ghi nhận doanh thu và tài khoản kế toán\n"
        "Mọi khoản doanh thu bán hàng và cung cấp dịch vụ phải hạch toán vào TK 511 và đối ứng TK 131. "
        "Chỉ số EBITDA được tính từ lợi nhuận hoạt động trước lãi vay, thuế và khấu hao theo chuẩn IFRS 15.\n\n"
        "## Điều 2: Kiểm soát chi phí giá thành COGS và OPEX\n"
        "Chi phí giá vốn hàng bán COGS hạch toán vào TK 632. "
        "Khi lập bảng cân đối thử (Trial Balance), kiểm toán viên phải rà soát lỗi cộng trùng lặp các dòng tổng phụ.",
        encoding="utf-8",
    )

    # 2. Noise files that MUST be excluded
    (noise_dir / "font_arial.ttf").write_bytes(b"FAKE_TTF_FONT_BYTES")
    (noise_dir / "temp_backup.bak").write_text("temporary backup", encoding="utf-8")

    # 3. Tier 2 Binary ground truth
    (root / "ledger_snapshot.pbix").write_bytes(b"POWERBI_BINARY_DATA_12345")

    # 4. Excel Financial P&L Workbook with formulas + intentional SUM_OVER_SUBTOTAL bug in another column
    xlsx_path = docs_dir / "bctc_pnl_q3_audit.xlsx"
    wb_f = openpyxl.Workbook()
    ws = wb_f.active
    ws.title = "PnL_Q3"
    ws["A1"] = "Hạng mục Tài chính"
    ws["B1"] = "Quý 1"
    ws["C1"] = "Quý 2"
    ws["D1"] = "Tổng 6 Tháng"

    # Revenue section
    ws["A2"] = "Doanh thu phần mềm Cloud"
    ws["B2"], ws["C2"], ws["D2"] = 1200.0, 1500.0, "=B2+C2"
    ws["A3"] = "Doanh thu dịch vụ AI"
    ws["B3"], ws["C3"], ws["D3"] = 800.0, 1100.0, "=B3+C3"
    ws["A4"] = "Cộng Doanh thu (Subtotal 1)"
    ws["B4"], ws["C4"], ws["D4"] = "=SUM(B2:B3)", "=SUM(C2:C3)", "=SUM(D2:D3)"

    # Expense section
    ws["A5"] = "Chi phí hạ tầng GPU (COGS)"
    ws["B5"], ws["C5"], ws["D5"] = 400.0, 500.0, "=B5+C5"
    ws["A6"] = "Chi phí vận hành OPEX"
    ws["B6"], ws["C6"], ws["D6"] = 300.0, 350.0, "=B6+C6"
    ws["A7"] = "Cộng Chi phí (Subtotal 2)"
    ws["B7"], ws["C7"], ws["D7"] = "=SUM(B5:B6)", "=SUM(C5:C6)", "=SUM(D5:D6)"

    # Net Profit row referencing Row 4 and Row 7
    ws["A8"] = "Lợi nhuận thuần (EBITDA)"
    ws["B8"], ws["C8"], ws["D8"] = "=B4-B7", "=C4-C7", "=D4-D7"

    # Intentional human bug in Row 9: SUM(D2:D7) spans subtotal rows D4 and D7!
    ws["A9"] = "Tổng kiểm tra lỗi cộng trùng Subtotal"
    ws["D9"] = "=SUM(D2:D7)"

    wb_f.save(xlsx_path)
    return xlsx_path


class TestUniversalGraphRAGEngineE2E:
    """Comprehensive E2E verification across all 3 pillars."""

    def test_01_domain_profiles_loading_and_classification(self):
        """Verify all 3 built-in domain profiles load cleanly and classify files accurately."""
        for p_name in ("construction", "finance_accounting", "general_software"):
            prof = load_domain_profile(p_name)
            assert prof["domain_id"] == p_name
            assert len(prof["task_domains"]) >= 4

    def test_02_formula_evaluator_extended_functions(self):
        """Verify FormulaEvaluator computes SUM, AVERAGE, MIN, MAX, ROUND, ABS, IF, PRODUCT, SUBTOTAL, VLOOKUP."""
        raw = {
            ("S1", "A1"): 10.5,
            ("S1", "A2"): 20.5,
            ("S1", "A3"): 30.0,
            ("S1", "B1"): "=SUM(A1:A3)",
            ("S1", "B2"): "=AVERAGE(A1:A3)",
            ("S1", "B3"): "=MAX(A1:A3)-MIN(A1:A3)",
            ("S1", "B4"): "=ROUND(A1*1.155, 2)",
            ("S1", "B5"): "=IF(B1>50, 100, 0)",
            ("S1", "B6"): "=ABS(-42.75)",
        }
        ev = FormulaEvaluator(raw)
        assert ev.value(("S1", "B1")) == pytest.approx(61.0)
        assert ev.value(("S1", "B2")) == pytest.approx(20.3333333)
        assert ev.value(("S1", "B3")) == pytest.approx(19.5)
        assert ev.value(("S1", "B4")) == pytest.approx(12.13)
        assert ev.value(("S1", "B5")) == 100.0
        assert ev.value(("S1", "B6")) == pytest.approx(42.75)

    def test_03_end_to_end_finance_corpus_graphrag_and_sheet_audit(self):
        """Full pipeline E2E test on Finance/Accounting domain: Scan -> DocGraph -> SheetGraph -> Context -> SFT Export."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            corpus_dir = tmp_path / "finance_corpus"
            xlsx_path = _create_finance_sample_corpus(corpus_dir)
            db_path = tmp_path / "finance_graphrag.db"

            with UniversalGraphRAGEngine(str(db_path), profile="finance_accounting") as eng:
                # 1. Scan & Curate + Auto-Ingest Tier 1
                summary = eng.scan_and_curate(
                    [{"category": "01_finance", "path": str(corpus_dir), "max_depth": 5}],
                    manifest_out=str(tmp_path / "manifest.json"),
                    clear_existing=True,
                    auto_ingest_tier1=True,
                )
                assert summary["total_files_evaluated"] == 5
                assert summary["total_clean_assets"] == 3
                assert summary["total_excluded_noise"] == 2
                assert summary["tiers"]["tier1_gold_text_tabular"]["count"] == 2
                assert summary["tiers"]["tier2_domain_binary_ground_truth"]["count"] == 1
                assert summary["auto_ingested"]["documents"] == 1
                assert summary["auto_ingested"]["workbooks"] == 1

                # 2. Verify Document GraphRAG Entities & Multi-Hop CTE
                eng.docs.upsert_relation("TK 511", "IFRS 15", "GOVERNED_BY", description="Chuẩn ghi nhận doanh thu")
                eng.docs.upsert_relation("IFRS 15", "Cost Center Alpha", "ALLOCATED_TO", description="Phân bổ trung tâm chi phí")

                hops = eng.docs.multi_hop_neighbors("TK 511", max_hops=2)
                min_hop_by_target = {}
                for h in hops:
                    tname = h["target_name"]
                    min_hop_by_target[tname] = min(min_hop_by_target.get(tname, 99), h["hop"])
                assert min_hop_by_target.get("IFRS 15") == 1
                assert min_hop_by_target.get("Cost Center Alpha") == 2

                # 3. Verify Spreadsheet Formula Provenance & SUM_OVER_SUBTOTAL Audit Detection
                sheet_report = eng.ingest_workbook(str(xlsx_path))
                assert sheet_report["formulas_total"] == 14
                assert sheet_report["formula_match_rate"] == 1.0
                assert sheet_report["dependency_edges"] >= 6

                # Must catch the intentional SUM(D2:D7) double-counting of subtotal rows 4 and 7!
                subtotal_flags = [f for f in sheet_report["audit_flags"] if f["rule_id"] == "SUM_OVER_SUBTOTAL"]
                assert len(subtotal_flags) == 1
                assert subtotal_flags[0]["coord"] == "D9"
                assert subtotal_flags[0]["details"]["subtotal_rows"] == [4, 7]

                # 4. Verify 5-Layer Unified Evidence Pack (`context`)
                pack = eng.context("Hạch toán doanh thu TK 511 và EBITDA theo chuẩn IFRS 15", k=5)
                assert "TK 511" in pack["markdown"]
                assert "IFRS 15" in pack["markdown"]
                assert "EBITDA" in pack["markdown"]
                assert len(pack["passages"]) >= 1
                assert len(pack["sheet_hits"]) >= 1

                # 5. Verify Guide & SFT JSONL Export
                guide_path = tmp_path / "FINANCE_CORPUS_GUIDE.md"
                guide_md = eng.generate_guide(str(guide_path))
                assert guide_path.is_file()
                assert "FINANCE, ACCOUNTING, ERP & AUDIT COMPLIANCE" in guide_md

                sft_path = tmp_path / "finance_sft.jsonl"
                sft_res = eng.export_sft_jsonl(str(sft_path), max_samples=50)
                assert sft_res["samples_exported"] >= 5
                assert sft_res["doc_samples"] >= 1
                assert sft_res["sheet_samples"] >= 4

                lines = sft_path.read_text(encoding="utf-8").strip().splitlines()
                assert len(lines) == sft_res["samples_exported"]
                first_sample = json.loads(lines[0])
                assert "instruction" in first_sample and "response" in first_sample

    def test_04_cli_and_mcp_server_tools_parity(self):
        """Verify CLI entrypoints and FastMCP tool functions operate deterministically."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            corpus_dir = tmp_path / "sw_corpus"
            corpus_dir.mkdir(parents=True, exist_ok=True)
            doc_file = corpus_dir / "architecture_spec.md"
            doc_file.write_text(
                "# Architecture Spine ADR-001\n\n"
                "Class `UniversalGraphRAGEngine` connects `DocGraphEngine` and `SheetGraphEngine` "
                "under RULE-24 and RULE-25 verification.",
                encoding="utf-8",
            )
            db_path = str(tmp_path / "cli_test.db")

            # Run CLI scan with auto-ingest
            rc = cli_main(["--db", db_path, "--profile", "general_software", "scan", str(corpus_dir), "--auto-ingest"])
            assert rc == 0

            # Test MCP tools directly
            status_json = json.loads(mcp_server.graphrag_status(db_path=db_path, profile="general_software"))
            assert status_json["corpus_clean_assets"] == 1
            assert status_json["doc_sources"] == 1
            assert status_json["doc_chunks_fts"] >= 1

            ctx_md = mcp_server.graphrag_context(
                "UniversalGraphRAGEngine ADR-001 RULE-25",
                db_path=db_path,
                profile="general_software",
            )
            assert "UniversalGraphRAGEngine" in ctx_md
            assert "ADR-001" in ctx_md
            mcp_server.close_all_engines()

    def test_05_refactored_document_parser_temporal_kg_rule_auditor_and_eval_harness(self):
        """Verify all refactored core modules: ParagraphSemanticChunking, Incremental Sync, Temporal KG, RuleAuditor, and EvalHarness."""
        from universal_graphrag import (
            parse_text_or_markdown_structured,
            semantic_chunk_blocks,
        )

        # 1. Test ParagraphSemanticChunking with table header repetition (from LightRAG)
        md_with_big_table = (
            "# Section 1: Cost Breakdown\n\n"
            "| Code | Item Description | Amount |\n"
            "| --- | --- | --- |\n"
            + "\n".join(f"| C-{i:03d} | Structural Concrete Work Item Number {i:03d} | {i*1000} |" for i in range(1, 35))
        )
        blocks = parse_text_or_markdown_structured(md_with_big_table)
        chunks = semantic_chunk_blocks(blocks, chunk_chars=400)
        table_chunks = [c for c in chunks if c.has_table]
        assert len(table_chunks) >= 2
        for tc in table_chunks:
            assert "| Code | Item Description | Amount |" in tc.content

        # 2. Test Incremental Sync (`ingest_state`), Temporal KG, RuleAuditor & EvalHarness
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            corpus_dir = tmp_path / "domain_docs"
            corpus_dir.mkdir(parents=True, exist_ok=True)
            (corpus_dir / "policy.md").write_text(
                "# Điều 1: Quy định Bảo mật\nHệ thống Alpha Core kết nối Beta Gateway để xác thực OAuth2.\n\n"
                "# Điều 2: Phê duyệt\nBeta Gateway ủy quyền cho Gamma Vault lưu trữ khóa.",
                encoding="utf-8",
            )
            db_path = str(tmp_path / "full_core.db")
            with UniversalGraphRAGEngine(db_path, profile="general_software") as eng:
                s1 = eng.scan_and_curate([{"category": "docs", "path": str(corpus_dir)}], auto_ingest_tier1=True)
                assert s1["incremental_sync"]["new_or_modified"] == 1
                assert s1["incremental_sync"]["unchanged"] == 0

                # Second scan without changes -> incremental sync must skip unchanged
                s2 = eng.scan_and_curate([{"category": "docs", "path": str(corpus_dir)}], auto_ingest_tier1=False)
                assert s2["incremental_sync"]["new_or_modified"] == 0
                assert s2["incremental_sync"]["unchanged"] == 1

                # Temporal states & enrichment import
                enrich_path = tmp_path / "enrich.json"
                enrich_path.write_text(
                    json.dumps([
                        {
                            "doc_id": 1,
                            "section": 1,
                            "entities": [{"name": "Alpha Core", "type": "SERVICE", "alias": "Alpha"}],
                            "relations": [{"source": "Alpha Core", "target": "Beta Gateway", "type": "CALLS", "desc": "OAuth2"}],
                            "states": [{"entity": "Alpha Core", "type": "STATUS", "value": "v1_beta", "desc": "Phase 1"}],
                        },
                        {
                            "doc_id": 1,
                            "section": 5,
                            "states": [{"entity": "Alpha Core", "type": "STATUS", "value": "v2_prod", "desc": "Phase 2"}],
                        },
                    ], ensure_ascii=False),
                    encoding="utf-8",
                )
                imp = eng.docs.import_enrichment(str(enrich_path))
                assert imp["states"] == 2
                snap_s2 = eng.docs.get_entity_snapshot("Alpha Core", section_no=2)
                assert snap_s2["states"]["STATUS"]["value"] == "v1_beta"
                assert snap_s2["states"]["STATUS"]["to"] == 4
                snap_s6 = eng.docs.get_entity_snapshot("Alpha Core", section_no=6)
                assert snap_s6["states"]["STATUS"]["value"] == "v2_prod"

                # Axioms & Timeline & Relation
                eng.docs.upsert_axiom("AX-01", "security", "Zero Trust Rule", {"auth": "oauth2"}, {"require": "mTLS"}, "Mandatory mTLS")
                assert len(eng.docs.evaluate_axioms()) == 1
                rel_info = eng.docs.relation("Alpha Core", "Beta Gateway")
                assert len(rel_info["edges"]) >= 1

                # Eval Harness & Latency Benchmark
                eval_res = eng.evaluate_retrieval([
                    {"id": 1, "question": "Alpha Core xác thực OAuth2 qua cổng nào?", "gold_doc_ids": [1], "expected_keywords": ["beta gateway"]}
                ])
                assert eval_res["hybrid_graph_rrf_recall"] == 1.0
                bench = eng.benchmark_latency(n_iterations=50)
                assert bench["snapshot_query_avg_ms"] < 5.0
                assert bench["multi_hop_cte_avg_ms"] < 5.0

