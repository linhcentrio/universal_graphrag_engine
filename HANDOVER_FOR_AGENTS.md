# 🕸️ UNIVERSAL GRAPHRAG & AI TRAINING CORPUS ENGINE — AGENT HANDOVER SPECIFICATION

> **Tài liệu Bàn giao Kỹ thuật Chuyên sâu cho AI Agent (AGY / Claude / Cursor / OpenCode) trên máy trạm mới**  
> **Phiên bản Engine**: 1.0.0 (Production Ground Truth)  
> **Vị trí lưu trữ Cloud Sync**: `G:\Other computers\LinhAI.dev\AI.dev\universal_graphrag_engine.zip` & `G:\Other computers\LinhAI.dev\AI.dev\universal_graphrag_engine\`

---

## 📌 1. TỔNG QUAN KIẾN TRÚC & 3 NGUYÊN TẮC BẤT BIẾN

Hệ thống hợp nhất 3 công nghệ lõi đã kiểm định thực chiến thành một **Universal Domain-Agnostic GraphRAG Engine** giúp biến hàng ngàn thư mục và tệp tin (Văn bản, Markdown, Word `.docx`, Code, Bảng tính Excel `.xlsx`) của bất kỳ lĩnh vực nào thành Đồ thị Tri thức (Knowledge Graph) và Tập dữ liệu Huấn luyện AI (SFT/DPO Corpus):

```mermaid
graph TD
    A["Hàng ngàn Thư mục & Files Đa Lĩnh Vực"] --> B["Pillar 1: CorpusIndexer (Lọc rác & Phân tầng Tier 1/2/3 theo DomainProfile)"]
    B --> C1["Pillar 2A: DocGraphEngine (FTS5 BM25 + Weighted RRF + Multi-Hop CTE)"]
    B --> C2["Pillar 2B: SheetGraphEngine (100% Formula Evaluator + Cell/Row Provenance + Audit)"]
    C1 & C2 --> D["Unified SQLite Kernel (WAL + 256MB MMAP, < 5ms latency)"]
    D --> E1["FastMCP Server (10 Tools cho AGY/Claude/Cursor)"]
    D --> E2["Pillar 3: Auto-Generator (DOMAIN_CORPUS_GUIDE.md + SFT dataset.jsonl)"]
    D --> E3["CLI Entrypoint (agy-graphrag) & In-Process Python SDK"]
```

### 3 Nguyên Tắc Bất Biến (Architectural Invariants):
1. **"AGY là Bộ Não, Module không gọi LLM ngoài"**: Toàn bộ quá trình quét kho dữ liệu, tách đoạn, trích xuất thực thể, tính toán công thức Excel và truy xuất đồ thị đa chặng đều chạy **100% cục bộ (in-process SQLite + Python)** với chi phí API = $0.
2. **"Hiệu năng Sub-Millisecond / Low-Latency nhờ SQLite WAL + MMAP 256MB"**: Cấu hình cứng `PRAGMA journal_mode = WAL; PRAGMA mmap_size = 268435456;`.
3. **"Kỷ luật Bằng chứng & Đối soát Số học 100%"**: Mọi đoạn văn trả về đều kèm tọa độ `[Doc#id:Sec#s:Chk#c]`, mọi ô công thức Excel đều được tính toán lại và đối soát với giá trị cache, tự động phát hiện lỗi cộng trùng tổng phụ (`SUM_OVER_SUBTOTAL`).

---

## ⚡ 2. CÀI ĐẶT 1-CLICK TRÊN MÁY MỚI (DÀNH CHO AGENT NHẬN BÀN GIAO)

Khi Agent trên máy khác giải nén `universal_graphrag_engine.zip`, chỉ cần chạy duy nhất lệnh sau để tự động cài đặt Python package, đăng ký Global Skill và gắn MCP Server vào Antigravity IDE:

```bash
python install_for_agent.py
```

Hoặc cài đặt thủ công:
```bash
pip install -e .
python -m pytest tests/test_universal_graphrag_e2e.py -v
```

---

## 🛠️ 3. HƯỚNG DẪN SỬ DỤNG CHO AGENT TRÊN LĨNH VỰC MỚI

### A. Sử dụng các Domain Profiles có sẵn (`profiles/*.json`)
- `construction`: Xây dựng, Dự toán QS, CAD/BIM, Giám sát hiện trường.
- `finance_accounting`: Tài chính, Kế toán, Kiểm toán BCTC, Thuế, ERP.
- `general_software`: Kỹ thuật phần mềm, Kiến trúc hệ thống, Nghiên cứu & Tài liệu chung.
- *Mở rộng ngành mới (Y tế, Pháp lý, Logistics...)*: Chỉ cần copy 1 file trong `profiles/` thành `profiles/<ten_nganh>.json` và khai báo `task_domains`, `tier_extensions`, `entity_patterns`.

### B. Sử dụng qua CLI `agy-graphrag`
```bash
# 1. Quét hàng ngàn thư mục, lọc rác, phân tầng 3 AI Tiers và tự động nạp Tier 1 vào GraphRAG
python -m universal_graphrag.cli --db domain_master.db --profile finance_accounting scan "D:/Kho_Tai_Chinh" --auto-ingest --manifest manifest.json

# 2. Nạp thêm bảng tính Excel phức tạp và đối soát 100% công thức
python -m universal_graphrag.cli --db domain_master.db ingest-sheet "D:/Kho_Tai_Chinh/BCTC_2026.xlsx"

# 3. Truy vấn gói bằng chứng 5 tầng cho câu hỏi
python -m universal_graphrag.cli --db domain_master.db context "Doanh thu TK 511 và EBITDA được quy định và tính toán thế nào?"

# 4. Tự động xuất cẩm nang DOMAIN_CORPUS_GUIDE.md và tập huấn luyện SFT (.jsonl)
python -m universal_graphrag.cli --db domain_master.db generate-guide DOMAIN_CORPUS_GUIDE.md
python -m universal_graphrag.cli --db domain_master.db export-sft sft_training.jsonl --max-samples 1000
```

### C. Sử dụng trực tiếp trong Python SDK
```python
from universal_graphrag import UniversalGraphRAGEngine

with UniversalGraphRAGEngine("domain_master.db", profile="construction") as eng:
    # Quét & nạp tự động
    summary = eng.scan_and_curate(
        [{"category": "01_core", "path": "./my_documents", "max_depth": 10}],
        auto_ingest_tier1=True
    )
    # Bổ sung quan hệ ngữ nghĩa vào đồ thị
    eng.docs.upsert_relation("Entity A", "Entity B", "DEPENDS_ON", description="Quan hệ phụ thuộc")
    # Truy xuất gói bằng chứng 5 tầng
    pack = eng.context("Câu hỏi nghiệp vụ")
    print(pack["markdown"])
```

---

## ✅ 4. BẰNG CHỨNG KIỂM ĐỊNH (VERIFIED E2E)

Bộ kiểm thử tự động `tests/test_universal_graphrag_e2e.py` đạt **5/5 PASSED (100%)**:
- `test_01`: Kiểm định phân loại 3 profiles (`construction`, `finance_accounting`, `general_software`).
- `test_02`: Kiểm định `FormulaEvaluator` trên 10 nhóm hàm Excel (`SUM`, `AVERAGE`, `MIN`, `MAX`, `ROUND`, `IF`, `ABS`, `PRODUCT`, `SUBTOTAL`, `VLOOKUP`).
- `test_03`: Kiểm định đầu-cuối (Scan $\rightarrow$ Lọc rác $\rightarrow$ DocGraph Multi-Hop CTE $\rightarrow$ SheetGraph bắt lỗi `SUM_OVER_SUBTOTAL` $\rightarrow$ 5-Layer Context $\rightarrow$ Xuất `DOMAIN_CORPUS_GUIDE.md` & `SFT.jsonl`).
- `test_04`: Kiểm định tương thích CLI & 10 công cụ FastMCP Server.
- `test_05`: Kiểm định toàn diện các Core Modules đã refactor (`ParagraphSemanticChunking` lặp tiêu đề bảng của LightRAG, đồng bộ gia số `ingest_state`, đồ thị trạng thái thời gian `get_entity_snapshot` & `recompute_state_ends`, `TabularRuleAuditor`, `evaluate_recall_at_k` & benchmark độ trễ `< 2ms`).

---

## 🧩 5. BẢN ĐỒ REFACTOR 12 CORE MODULES TRONG `universal_graphrag/`

Toàn bộ các thuật toán từ dự án gốc và các repo tham khảo đã được **refactor sạch hoàn toàn thành 12 Core Modules tái sử dụng cho mọi lĩnh vực** (không chứa dữ liệu `.db` đặc thù hay tên hàm gắn cứng với dự án cũ):

| Core Module (`universal_graphrag/`) | Nguồn gốc Refactor (Proven & Reference Repos) | Chức năng Cốt lõi (100% Domain-Agnostic & Standalone) |
| :--- | :--- | :--- |
| **`kernel.py`** | `trach_nhat_master_graph.py` + `simple-graph/sql/*.sql` + `lightrag/kg/file_fingerprint.py` | SQLite Kernel (`WAL + mmap 256MB`), 17 bảng hợp nhất (`ingest_state`, `kg_text_fts`, `kg_text_vocab`, `kg_nodes`, `kg_edges`, `kg_states`, `kg_axioms`, `sheet_cell`, `sheet_row`, `sheet_edge`...) và hàm truy vấn cạnh Inbound/Outbound. |
| **`document_parser.py`** | `lightrag/parser/docx` + `lightrag/chunker/paragraph_semantic.py` + `docling` bridge | Bóc tách cấu trúc `.docx` (gồm cả bảng `<w:tbl>`), Markdown, HTML, Code, PDF; chia chunk theo thuật toán `ParagraphSemanticChunking` (`HeadingBlocks`, `TableRowSplit` tự động lặp lại dòng tiêu đề bảng ở mọi mảnh cắt, `AnchorSplit`, `LevelMerge`). |
| **`corpus_indexer.py`** | `build_deep_aec_index.py` + `curate_ai_construction_corpus.py` + `lightrag/kg/file_fingerprint.py` | Quét đệ quy hàng ngàn thư mục kèm **Đồng bộ gia số (`ingest_state` mtime + sha256)** (chạy lần 2 chỉ xử lý file mới/đổi, đánh dấu file xóa) và phân tầng 3 AI Tiers theo `profiles/*.json`. |
| **`doc_graph.py`** | `trach_nhat_memory.py` + `trach_nhat_kg_builder.py` + `trach_nhat_master_graph.py` | Khai thác thực thể tự động (`capital_runs` lọc đại từ đầu câu + regex ngành), nạp JSON enrichment (`import_enrichment`), tự động khép khoảng trạng thái thời gian (`recompute_state_ends`), truy xuất `get_entity_snapshot`, `timeline`, `relation`, `evaluate_axioms`, `multi_hop_neighbors` (Recursive CTE) và **7-Plan BM25 + `fts5vocab` IDF Rarity + Weighted RRF**. |
| **`formula_eval.py`** | `aec_graphrag/ingest/formula_eval.py` | Bộ giải công thức Excel đệ quy độc lập (`SUM`, `AVERAGE`, `MIN`, `MAX`, `ROUND`, `ABS`, `IF`, `PRODUCT`, `SUBTOTAL`, `VLOOKUP`, `COUNT`, `COUNTA`). |
| **`sheet_graph.py`** | `aec_graphrag/ingest/ctc_takeoff.py` | Dựng đồ thị phụ thuộc ô/dòng (`sheet_cell` $\rightarrow$ `sheet_edge`), đối soát 100% công thức với giá trị cache Excel, tự động bắt lỗi cộng trùng tổng phụ (`SUM_OVER_SUBTOTAL`). |
| **`rule_auditor.py`** | `aec_graphrag/verify/rule24_audit.py` | Bộ kiểm toán quy tắc bảng tính cấu hình được (`POSITIVE_UNDER_DEDUCTION`, `ABNORMAL_DEDUCTION_FACTOR`, `STATIC_VALUE_INSTEAD_OF_FORMULA`, `COMPANION_RATIO_OUT_OF_BOUNDS`). |
| **`eval_harness.py`** | `novel_graph_memory_engine/eval/eval_retrieval.py` + `trach_nhat_master_graph.py` | Khung đánh giá `Recall@K`, so sánh A/B (`Hybrid Graph+RRF` vs `Pure FTS5 BM25`), và đo benchmark độ trễ SQLite (`< 2ms`). |
| **`exporter.py`** | `AEC_AI_TRAINING_CORPUS.md` generator | Tự động xuất tài liệu `DOMAIN_CORPUS_GUIDE.md` và tập huấn luyện `sft_dataset.jsonl`. |
| **`web_server.py`** | `trach_nhat_master_graph.py` (`serve()`) | HTTP Server đa luồng kèm giao diện Web Explorer hỏi đáp trực quan (`GET /`, `GET /health`, `POST /ask`). |
| **`engine.py` & `cli.py`** | Unified Facade & CLI (`agy-graphrag`) | Lớp mặt tiền hợp nhất toàn bộ 3 trụ cột và giao diện dòng lệnh CLI. |
| **`mcp_server.py`** | `trach_nhat_mcp_server.py` | FastMCP Stdio Server cung cấp 10 công cụ MCP chuẩn cho AGY / Claude / Cursor. |


