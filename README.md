# 🕸️ Universal GraphRAG, Tabular Formula Provenance & AI Training Corpus Engine (`universal-graphrag-engine`)

> **Phiên bản**: 1.0.0 (Production Ground Truth)  
> **Kiến trúc**: In-process SQLite (WAL + 256MB MMAP + FTS5 BM25 + Weighted RRF + Recursive CTE Graph + Deterministic Excel Formula AST)  
> **Đối tượng phục vụ**: Antigravity (AGY), Claude Desktop, Cursor, OpenCode & Multi-Agent Subagents

---

## 📌 1. Tổng Quan Kiến Trúc 3 Trụ Cột

Module này hợp nhất 3 công nghệ lõi đã được kiểm định thực chiến thành một **SDK & MCP Server đa lĩnh vực (Domain-Agnostic)**:

1. **Trụ cột 1 — Universal Corpus Scanner & 3-Tier AI Training Curation (`corpus_indexer.py`)**
   - Quét hàng ngàn thư mục/tệp tin, lọc bỏ tệp nhiễu (`excluded_noise`) và phân tầng tự động vào 3 tầng huấn luyện AI (`tier1_gold_text_tabular`, `tier2_domain_binary_ground_truth`, `tier3_reference_archive_media`) theo file cấu hình JSON (`profiles/*.json`).
   - Có sẵn 3 bộ Domain Profile mẫu:
     - `construction`: Xây dựng, Dự toán QS, CAD/BIM, Giám sát hiện trường.
     - `finance_accounting`: Tài chính, Kế toán, Kiểm toán BCTC, Thuế, ERP.
     - `general_software`: Kỹ thuật phần mềm, Kiến trúc hệ thống, Nghiên cứu & Tài liệu chung.

2. **Trụ cột 2 — Hybrid Dual-Modal GraphRAG Kernel (`doc_graph.py` + `sheet_graph.py` + `formula_eval.py`)**
   - **Document & Code GraphRAG (`DocGraphEngine`)**: Tách đoạn ngữ nghĩa, lập chỉ mục SQLite FTS5 (`unicode61 remove_diacritics 2`), trích xuất thực thể (`kg_nodes`) và cạnh đồng xuất hiện/ngữ nghĩa (`kg_edges`), duyệt đồ thị đa chặng (`Recursive CTE multi-hop < 1ms`), truy xuất **Hybrid BM25 + Weighted RRF**.
   - **Tabular & Spreadsheet Formula GraphRAG (`SheetGraphEngine`)**: Nạp bảng tính `.xlsx`, tự động tính toán lại và đối soát 100% công thức (`SUM`, `PRODUCT`, `SUBTOTAL`, `VLOOKUP`, `IF`, `AVERAGE`, `MIN`, `MAX`, `ROUND`, `ABS`), xây dựng đồ thị phụ thuộc ô/dòng (`sheet_edge`) và tự động phát hiện lỗi con người cộng trùng lặp tổng phụ (`SUM_OVER_SUBTOTAL`).

3. **Trụ cột 3 — Agent Knowledge Delivery, MCP Server & SFT Exporter (`mcp_server.py` + `exporter.py` + `cli.py`)**
   - **FastMCP Server (`universal_graphrag`)**: Cung cấp 10 công cụ MCP để AGY truy vấn bằng chứng 5 tầng (`graphrag_context`) mà không cần gọi LLM ngoài.
   - **Auto-Generator**: Tự động sinh cẩm nang `DOMAIN_CORPUS_GUIDE.md` và xuất tập dữ liệu huấn luyện SFT `dataset.jsonl` có đính kèm trích dẫn nguồn gốc.

---

## 🚀 2. Cài Đặt & Sử Dụng Nhanh (CLI & Python SDK)

### Cài đặt Editable Package
```bash
pip install -e modules/universal-graphrag-engine
```

### Sử dụng qua CLI `agy-graphrag`
```bash
# 1. Quét thư mục dự án bất kỳ và tự động nạp Tier 1 vào GraphRAG
python -m universal_graphrag.cli --db my_domain.db --profile finance_accounting scan ./my_docs --auto-ingest

# 2. Nạp bảng tính Excel và đối soát công thức 100%
python -m universal_graphrag.cli --db my_domain.db ingest-sheet ./financial_report.xlsx

# 3. Truy xuất gói bằng chứng 5 tầng cho câu hỏi
python -m universal_graphrag.cli --db my_domain.db context "Chi phí vận hành OPEX quý 3 tính theo công thức nào?"

# 4. Tự động sinh cẩm nang DOMAIN_CORPUS_GUIDE.md & xuất tập huấn luyện SFT (.jsonl)
python -m universal_graphrag.cli --db my_domain.db generate-guide ./DOMAIN_CORPUS_GUIDE.md
python -m universal_graphrag.cli --db my_domain.db export-sft ./sft_training.jsonl
```
