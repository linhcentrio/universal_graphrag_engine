"""
universal_graphrag/cli.py
=========================
Command-Line Interface (`agy-graphrag`) for scanning corpora, building Hybrid GraphRAG,
reconciling Excel formulas, querying 5-layer evidence packs, and exporting SFT datasets.
"""
from __future__ import annotations

import argparse
import json
import sys

from .engine import UniversalGraphRAGEngine

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="agy-graphrag",
        description="Universal GraphRAG, Tabular Formula Provenance & AI Training Corpus Engine for AGY",
    )
    parser.add_argument("--db", default="universal_graphrag.db", help="Path to unified SQLite database")
    parser.add_argument(
        "--profile",
        default="general_software",
        help="Domain profile name (construction, finance_accounting, general_software) or JSON path",
    )

    sub = parser.add_subparsers(dest="cmd", required=True)

    # 1. scan
    p_scan = sub.add_parser("scan", help="Scan folders and curate 3-Tier AI Training Corpus")
    p_scan.add_argument("paths", nargs="+", help="Directories or files to scan")
    p_scan.add_argument("--category", default="01_main_corpus", help="Category label")
    p_scan.add_argument("--max-depth", type=int, default=10, help="Max directory recursion depth")
    p_scan.add_argument("--manifest", default=None, help="Output manifest JSON path")
    p_scan.add_argument("--clear", action="store_true", help="Clear existing corpus index before scanning")
    p_scan.add_argument("--auto-ingest", action="store_true", help="Auto-ingest Tier 1 docs and sheets into GraphRAG")

    # 2. ingest-doc
    p_doc = sub.add_parser("ingest-doc", help="Ingest a document or directory into Document GraphRAG")
    p_doc.add_argument("path", help="File or directory path")
    p_doc.add_argument("--chunk-size", type=int, default=900, help="Target chunk size in chars")

    # 3. ingest-sheet
    p_sheet = sub.add_parser("ingest-sheet", help="Ingest an Excel workbook and reconcile all formulas")
    p_sheet.add_argument("xlsx_path", help="Path to .xlsx workbook")

    # 4. context
    p_ctx = sub.add_parser("context", help="Retrieve 5-Layer Evidence Pack for a question")
    p_ctx.add_argument("question", help="Question or topic to retrieve evidence for")
    p_ctx.add_argument("-k", type=int, default=8, help="Max passages to return")

    # 5. entity
    p_ent = sub.add_parser("entity", help="Inspect an entity card and multi-hop connections")
    p_ent.add_argument("name", help="Entity name")

    # 6. export-sft
    p_sft = sub.add_parser("export-sft", help="Export SFT Instruction-Response dataset (.jsonl)")
    p_sft.add_argument("output", help="Output .jsonl path")
    p_sft.add_argument("--max-samples", type=int, default=500, help="Maximum SFT samples")

    # 7. generate-guide
    p_guide = sub.add_parser("generate-guide", help="Auto-generate DOMAIN_CORPUS_GUIDE.md for AGY")
    p_guide.add_argument("output", help="Output .md path")

    # 8. status
    sub.add_parser("status", help="Show database telemetry and counts")

    args = parser.parse_args(argv)
    eng = UniversalGraphRAGEngine(args.db, profile=args.profile)

    if args.cmd == "scan":
        targets = [{"category": args.category, "path": p, "max_depth": args.max_depth} for p in args.paths]
        res = eng.scan_and_curate(
            targets,
            manifest_out=args.manifest,
            clear_existing=args.clear,
            auto_ingest_tier1=args.auto_ingest,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "ingest-doc":
        import os

        if os.path.isdir(args.path):
            res = eng.docs.ingest_directory(args.path, chunk_size=args.chunk_size)
        else:
            res = eng.ingest_document(args.path, chunk_size=args.chunk_size)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "ingest-sheet":
        res = eng.ingest_workbook(args.xlsx_path)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "context":
        pack = eng.context(args.question, k=args.k)
        print(pack["markdown"])
    elif args.cmd == "entity":
        card = eng.docs.entity_card(args.name)
        card["multi_hop"] = eng.docs.multi_hop_neighbors(args.name, max_hops=2)
        print(json.dumps(card, ensure_ascii=False, indent=2))
    elif args.cmd == "export-sft":
        res = eng.export_sft_jsonl(args.output, max_samples=args.max_samples)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "generate-guide":
        eng.generate_guide(args.output)
        print(json.dumps({"status": "generated", "output": args.output}, ensure_ascii=False, indent=2))
    elif args.cmd == "status":
        print(json.dumps(eng.status(), ensure_ascii=False, indent=2))
    eng.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
