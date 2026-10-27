---
name: universal-graphrag-engine
description: Động cơ GraphRAG Đa Lĩnh Vực (Universal Domain-Agnostic GraphRAG), Đối soát Công thức Bảng tính (Tabular Formula Provenance) và Phân tầng Kho Dữ liệu Huấn luyện AI (3-Tier Corpus Indexer) cho AGY. Sử dụng khi cần biến hàng ngàn thư mục/files (Văn bản, Markdown, Word, PDF, Code, Excel) của bất kỳ ngành nào (Tài chính, Xây dựng, Phần mềm, Pháp lý, Y tế...) thành đồ thị tri thức SQLite FTS5 + RRF + Multi-Hop CTE và xuất tập huấn luyện SFT JSONL.
---

# 🕸️ Universal GraphRAG & AI Training Corpus Skill (`universal-graphrag-engine`)

## 1. Khi Nào Sử Dụng Skill Này
Kích hoạt ngay khi người dùng yêu cầu:
- Quét hàng ngàn thư mục/files để lọc rác và phân tầng dữ liệu huấn luyện AI (Tier 1 Gold, Tier 2 Binary Ground Truth, Tier 3 Reference).
- Xây dựng hệ thống **GraphRAG cục bộ siêu tốc (< 10ms)** cho bất kỳ lĩnh vực nào mà không tốn chi phí gọi API LLM bên ngoài.
- Đối soát công thức bảng tính Excel (`.xlsx`), truy vết phả hệ số liệu (Cell/Row Provenance) và tự động bắt lỗi cộng trùng tổng phụ (`SUM_OVER_SUBTOTAL`).
- Tự động sinh cẩm nang `DOMAIN_CORPUS_GUIDE.md` và xuất tập dữ liệu huấn luyện SFT `dataset.jsonl` có đính kèm trích dẫn nguồn gốc.

---

## 2. Bộ 10 Công Cụ MCP (`universal_graphrag`)
1. `graphrag_context(question, k=8, db_path?, profile?)`: **(Công cụ chính)** Truy xuất gói bằng chứng 5 tầng (Entities, Co-occurrence, Multi-Hop CTE Paths, BM25+RRF Document Passages, và Spreadsheet Formula Rows).
2. `graphrag_scan_corpus(folder_path, profile, category, max_depth, auto_ingest_tier1, db_path?)`: Quét thư mục, lọc rác, phân tầng 3 AI Tiers và tự động nạp Tier 1 vào GraphRAG.
3. `graphrag_query_corpus(keyword?, ai_tier?, task_domain?, limit=20, db_path?)`: Truy vấn danh sách file sạch theo Tier hoặc miền nghiệp vụ.
4. `graphrag_ingest_document(path, category?, task_domain?, db_path?)`: Nạp tài liệu (`.md`, `.txt`, `.docx`, `.py`, `.sql`, `.json`) hoặc cả thư mục vào DocGraph.
5. `graphrag_ingest_workbook(xlsx_path, db_path?)`: Nạp bảng tính `.xlsx`, đối soát 100% công thức toán học và kiểm toán lỗi `SUM_OVER_SUBTOTAL`.
6. `graphrag_search(query, k=8, db_path?)`: Tìm kiếm toàn văn Hybrid BM25 + Weighted RRF.
7. `graphrag_entity(name, max_hops=2, db_path?)`: Xem thẻ thực thể và đường đi đồ thị đa chặng (Recursive CTE).
8. `graphrag_enrich(source_entity, target_entity, relation_type, description?, db_path?)`: Bổ sung cạnh quan hệ ngữ nghĩa vào đồ thị.
9. `graphrag_export_training(output_jsonl_path, output_guide_md_path?, max_samples=500, db_path?)`: Xuất file huấn luyện `.jsonl` SFT và sinh `DOMAIN_CORPUS_GUIDE.md`.
10. `graphrag_status(db_path?)`: Kiểm tra số lượng tài sản, chunks, nodes, edges, formulas trong DB.
