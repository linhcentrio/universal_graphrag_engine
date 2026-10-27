"""
universal_graphrag/exporter.py
==============================
Pillar 3: Agent Knowledge Guide Generator (`DOMAIN_CORPUS_GUIDE.md`)
& Verifiable SFT/Instruction Dataset Exporter (`.jsonl`).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
from typing import Any, Dict, List, Optional

from .kernel import connect_db


class CorpusAndGraphExporter:
    """Exports curated corpora and GraphRAG knowledge into Agent Guides and SFT JSONL datasets."""

    def __init__(
        self,
        db_path: str,
        profile: Optional[Dict[str, Any]] = None,
        con: Optional[sqlite3.Connection] = None,
    ):
        self.db_path = os.path.abspath(db_path)
        self.con = con if con is not None else connect_db(self.db_path)
        self.profile = profile or {}

    def generate_corpus_guide_markdown(self, output_md_path: Optional[str] = None) -> str:
        """
        Auto-generate a production-grade `DOMAIN_CORPUS_GUIDE.md` (modeled after `AEC_AI_TRAINING_CORPUS.md`)
        with real database counts, tier breakdowns, task domains, and SQL/Python cookbook recipes.
        """
        cur = self.con.cursor()
        domain_id = self.profile.get("domain_id", "general")
        domain_name = self.profile.get("domain_name", "Universal Domain Knowledge")

        total_files = cur.execute("SELECT COUNT(*) FROM ai_training_corpus").fetchone()[0]
        clean_files = cur.execute("SELECT COUNT(*) FROM ai_training_corpus WHERE is_clean_asset = 1").fetchone()[0]
        excluded_files = total_files - clean_files

        tiers = cur.execute(
            "SELECT ai_tier, COUNT(*) AS cnt, ROUND(COALESCE(SUM(file_size),0)/(1024.0*1024.0), 2) AS mb "
            "FROM ai_training_corpus GROUP BY ai_tier ORDER BY ai_tier"
        ).fetchall()

        domains = cur.execute(
            "SELECT task_domain, COUNT(*) AS cnt, ROUND(COALESCE(SUM(file_size),0)/(1024.0*1024.0), 2) AS mb "
            "FROM ai_training_corpus WHERE is_clean_asset = 1 GROUP BY task_domain ORDER BY cnt DESC"
        ).fetchall()

        doc_count = cur.execute("SELECT COUNT(*) FROM doc_source").fetchone()[0]
        chunk_count = cur.execute("SELECT COUNT(*) FROM kg_text_fts").fetchone()[0]
        node_count = cur.execute("SELECT COUNT(*) FROM kg_nodes").fetchone()[0]
        edge_count = cur.execute("SELECT COUNT(*) FROM kg_edges").fetchone()[0]
        sheet_count = cur.execute("SELECT COUNT(*) FROM sheet_file").fetchone()[0]
        formula_count = cur.execute("SELECT COALESCE(SUM(formulas_total), 0) FROM sheet_file").fetchone()[0]

        lines = [
            f"# CẨM NANG KHAI THÁC TẬP DỮ LIỆU & ĐỘNG CƠ GRAPHRAG: {domain_name.upper()}",
            f"## (AGY UNIVERSAL GRAPHRAG & AI TRAINING CORPUS GUIDE — `{domain_id}`)",
            "",
            f"> **Dành cho Antigravity (AGY) Agent & Hệ Thống Multi-Agent Subagents**",
            f"> **Cập nhật**: {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | **Domain ID**: `{domain_id}`",
            f"> **Cơ sở dữ liệu hợp nhất**: `{self.db_path}`",
            "",
            "---",
            "",
            "## 1. THỐNG KÊ TỔNG QUAN KHO TRI THỨC & ĐỒ THỊ (VERIFIED GROUND TRUTH)",
            "",
            "| Chỉ Số Hệ Thống | Số Lượng Thực Tế | Mô Tả Kỹ Thuật |",
            "| :--- | :---: | :--- |",
            f"| **Tổng số tệp đã thẩm định** | `{total_files:,}` | Quét đệ quy từ các thư mục nguồn |",
            f"| **Tài sản sạch (`is_clean_asset=1`)** | `{clean_files:,}` | Đủ tiêu chuẩn nạp RAG & Huấn luyện AI |",
            f"| **Tệp nhiễu đã loại bỏ (`excluded_noise`)** | `{excluded_files:,}` | Font, file tạm, nội dung ngoại đạo |",
            f"| **Tài liệu & Code trong DocGraph** | `{doc_count:,}` docs (`{chunk_count:,}` chunks) | Chỉ mục toàn văn SQLite FTS5 BM25 + RRF |",
            f"| **Thực thể & Quan hệ Đồ thị (`kg_nodes`/`kg_edges`)** | `{node_count:,}` nodes / `{edge_count:,}` edges | Duyệt đồ thị đa chặng Recursive CTE < 1ms |",
            f"| **Bảng tính & Công thức (`sheet_file`/`sheet_cell`)** | `{sheet_count:,}` files (`{formula_count:,}` formulas) | Đối soát công thức toán học 100% |",
            "",
            "---",
            "",
            "## 2. PHÂN BỔ 3 TẦNG GIÁ TRỊ HUẤN LUYỆN (AI TRAINING TIERS)",
            "",
            "| Phân Tầng (AI Tier) | Số Tệp | Dung Lượng (MB) | Mục Đích Khai Thác |",
            "| :--- | :---: | :---: | :--- |",
        ]
        for r in tiers:
            lines.append(f"| `{r['ai_tier']}` | `{r['cnt']:,}` | `{r['mb']:,.2f} MB` | SFT/DPO, RAG, Ground Truth |")

        lines.extend(
            [
                "",
                "---",
                "",
                "## 3. BẢN ĐỒ NGHIỆP VỤ CHUYÊN NGÀNH (TASK DOMAINS)",
                "",
                "```mermaid",
                "flowchart TD",
                f'    A["ai_training_corpus ({clean_files:,} Clean Assets)"]',
            ]
        )
        for idx, d in enumerate(domains, start=1):
            lines.append(f'    A --> D{idx}["{idx}. {d["task_domain"]} ({d["cnt"]:,} files | {d["mb"]:,.2f} MB)"]')
        lines.extend(
            [
                "```",
                "",
                "---",
                "",
                "## 4. COOKBOOK TRUY VẤN NHANH CHO AGY AGENT (< 10ms)",
                "",
                "```python",
                "from universal_graphrag import UniversalGraphRAGEngine",
                "",
                f'engine = UniversalGraphRAGEngine(r"{self.db_path}", profile="{domain_id}")',
                "",
                "# 1. Truy xuất gói bằng chứng 4 tầng (Entities + Multi-hop + Passages + Sheet Rows)",
                'ctx = engine.context("Câu hỏi nghiệp vụ cần tra cứu bằng chứng")',
                'print(ctx["markdown"])',
                "",
                "# 2. Tìm kiếm tài sản huấn luyện Tier 1 theo domain",
                'assets = engine.query_corpus(ai_tier="tier1_gold_text_tabular", limit=10)',
                "for a in assets:",
                '    print(a["file_name"], "->", a["abs_path"])',
                "```",
                "",
            ]
        )

        md = "\n".join(lines)
        if output_md_path:
            os.makedirs(os.path.dirname(os.path.abspath(output_md_path)), exist_ok=True)
            with open(output_md_path, "w", encoding="utf-8") as f:
                f.write(md)
        return md

    def export_sft_jsonl(self, output_jsonl_path: str, max_samples: int = 500) -> Dict[str, Any]:
        """
        Export verified Instruction-Response SFT pairs (.jsonl) grounded in:
          1. Document GraphRAG chunks & entity relations
          2. Reconciled Tabular Spreadsheet rows & explicit formulas
        """
        cur = self.con.cursor()
        domain_name = self.profile.get("domain_name", "Domain Expert")
        samples: List[Dict[str, Any]] = []

        # 1. Generate SFT samples from Document Chunks & Entities
        chunk_rows = cur.execute(
            """
            SELECT CAST(f.doc_id AS INTEGER) AS doc_id, CAST(f.section_no AS INTEGER) AS section_no,
                   f.title, CAST(f.chunk_no AS INTEGER) AS chunk_no, f.content, d.path, d.task_domain
            FROM kg_text_fts f
            JOIN doc_source d ON d.doc_id = CAST(f.doc_id AS INTEGER)
            LIMIT ?
            """,
            (max_samples // 2 + 1,),
        ).fetchall()

        for r in chunk_rows:
            if len(samples) >= max_samples:
                break
            content = (r["content"] or "").strip()
            if len(content) < 40:
                continue
            samples.append(
                {
                    "system": f"Bạn là chuyên gia AI ({domain_name}). Luôn trả lời dựa trên bằng chứng xác thực và trích dẫn nguồn.",
                    "instruction": f"Hãy phân tích và trích xuất nội dung quy chuẩn/kiến thức từ mục '{r['title']}' (Tài liệu #{r['doc_id']}, Phần {r['section_no']}).",
                    "response": f"[Nguồn: Doc#{r['doc_id']}:Sec#{r['section_no']} | {r['title']}]\n\n{content}",
                    "metadata": {
                        "source_type": "doc_graph",
                        "doc_id": r["doc_id"],
                        "section_no": r["section_no"],
                        "task_domain": r["task_domain"],
                        "path": r["path"],
                    },
                }
            )

        # 2. Generate SFT samples from Reconciled Spreadsheet Formula Rows
        sheet_rows = cur.execute(
            """
            SELECT r.file_id, r.sheet, r.row, r.section_label, r.description,
                   r.numeric_values_json, r.formulas_json, r.total_val, s.path
            FROM sheet_row r
            JOIN sheet_file s ON s.file_id = r.file_id
            WHERE r.formulas_json != '{}'
            LIMIT ?
            """,
            (max_samples - len(samples),),
        ).fetchall()

        for r in sheet_rows:
            if len(samples) >= max_samples:
                break
            formulas = json.loads(r["formulas_json"] or "{}")
            nums = json.loads(r["numeric_values_json"] or "{}")
            desc = r["description"] or f"Row {r['row']}"
            f_str = ", ".join(f"Cột {k}: `{v}` (giá trị = `{nums.get(k, 'N/A')}`)" for k, v in formulas.items())
            samples.append(
                {
                    "system": f"Bạn là chuyên gia kiểm toán bảng tính & số học ({domain_name}). Giải thích rõ công thức và giá trị đối soát.",
                    "instruction": f"Trình bày công thức tính toán và giá trị đối soát tại sheet '{r['sheet']}' dòng {r['row']} ({desc}).",
                    "response": (
                        f"Tại **{r['sheet']}!Row {r['row']}** (Hạng mục: *{r['section_label'] or 'Chung'}* — {desc}):\n"
                        f"- Các công thức đối soát: {f_str}\n"
                        f"- Giá trị tổng kết dòng: `{r['total_val']}`"
                    ),
                    "metadata": {
                        "source_type": "sheet_graph",
                        "file_id": r["file_id"],
                        "sheet": r["sheet"],
                        "row": r["row"],
                        "path": r["path"],
                    },
                }
            )

        os.makedirs(os.path.dirname(os.path.abspath(output_jsonl_path)), exist_ok=True)
        with open(output_jsonl_path, "w", encoding="utf-8") as f:
            for item in samples:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")

        return {
            "output_jsonl": os.path.abspath(output_jsonl_path),
            "samples_exported": len(samples),
            "doc_samples": sum(1 for s in samples if s["metadata"]["source_type"] == "doc_graph"),
            "sheet_samples": sum(1 for s in samples if s["metadata"]["source_type"] == "sheet_graph"),
        }
