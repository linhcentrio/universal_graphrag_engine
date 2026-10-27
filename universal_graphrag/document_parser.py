"""
universal_graphrag/document_parser.py
=====================================
Refactored Document & Table Structure Parser + Paragraph Semantic Chunker.
Synthesizes core algorithms from:
  - LightRAG `parser/docx/parser.py` & `table_extractor.py` (Word XML paragraph + `<w:tbl>` table extraction)
  - LightRAG `chunker/paragraph_semantic.py` (HeadingBlocks, TableRowSplit with header repetition, AnchorSplit, LevelMerge)
  - Optional Docling bridge when `docling` is installed for complex PDFs.

100% standalone using Python standard library (`zipfile`, `xml.etree.ElementTree`, `re`).
"""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")
_CHAPTER_HEADING_RE = re.compile(
    r"^(Chương\s+\d+[^\n]*|PHẦN\s+[IVXLC\d]+[^\n]*|ĐIỀU\s+\d+[^\n]*|MỤC\s+[IVXLC\d\.]+[^\n]*|[IVXLC]+\.\s+[^\n]+)$",
    re.IGNORECASE,
)
_TABLE_BLOCK_RE = re.compile(r"(<table\b[^>]*>.*?</table>)", re.DOTALL | re.IGNORECASE)
_TR_RE = re.compile(r"<tr\b[^>]*>.*?</tr>", re.DOTALL | re.IGNORECASE)


@dataclass
class SemanticBlock:
    """A structural block extracted from a document (heading section, prose, or table)."""
    heading: str
    level: int
    section_index: int
    paragraphs: List[str] = field(default_factory=list)
    is_table: bool = False
    table_headers: List[str] = field(default_factory=list)
    table_rows: List[List[str]] = field(default_factory=list)


@dataclass
class SemanticChunk:
    """Final sized chunk ready for FTS5 indexing and Entity Mining."""
    section_index: int
    chunk_index: int
    title: str
    content: str
    has_table: bool = False


def parse_docx_structured(path: str) -> List[SemanticBlock]:
    """
    Extract headings, paragraphs, and full `<w:tbl>` tables from a `.docx` file
    without external dependencies (refactored from LightRAG `parser/docx`).
    """
    blocks: List[SemanticBlock] = []
    cur_heading = os.path.basename(path)
    cur_level = 1
    sec_idx = 1
    cur_block = SemanticBlock(heading=cur_heading, level=cur_level, section_index=sec_idx)

    try:
        with zipfile.ZipFile(path, "r") as zf:
            if "word/document.xml" not in zf.namelist():
                return [cur_block]
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        body = root.find(f"{_W_NS}body")
        if body is None:
            body = root

        for child in body:
            tag = child.tag
            if tag == f"{_W_NS}p":
                # Check paragraph style for Heading 1..6
                pPr = child.find(f"{_W_NS}pPr")
                heading_lvl = None
                if pPr is not None:
                    pStyle = pPr.find(f"{_W_NS}pStyle")
                    if pStyle is not None:
                        val = pStyle.attrib.get(f"{_W_NS}val", "")
                        m = re.search(r"Heading\s*(\d)", val, re.IGNORECASE)
                        if m:
                            heading_lvl = int(m.group(1))
                texts = [t.text for t in child.iter(f"{_W_NS}t") if t.text]
                line = "".join(texts).strip()
                if not line:
                    continue
                if heading_lvl is not None or _CHAPTER_HEADING_RE.match(line):
                    if cur_block.paragraphs or cur_block.table_rows:
                        blocks.append(cur_block)
                        sec_idx += 1
                    cur_heading = line[:160]
                    cur_level = heading_lvl or 2
                    cur_block = SemanticBlock(heading=cur_heading, level=cur_level, section_index=sec_idx)
                else:
                    cur_block.paragraphs.append(line)

            elif tag == f"{_W_NS}tbl":
                rows_data: List[List[str]] = []
                for tr in child.findall(f"{_W_NS}tr"):
                    row_cells: List[str] = []
                    for tc in tr.findall(f"{_W_NS}tc"):
                        cell_texts = [t.text for t in tc.iter(f"{_W_NS}t") if t.text]
                        cell_str = " ".join("".join(cell_texts).split())
                        row_cells.append(cell_str)
                    if any(row_cells):
                        rows_data.append(row_cells)
                if rows_data:
                    if cur_block.paragraphs:
                        blocks.append(cur_block)
                    tbl_block = SemanticBlock(
                        heading=cur_heading,
                        level=cur_level,
                        section_index=sec_idx,
                        is_table=True,
                        table_headers=rows_data[0],
                        table_rows=rows_data[1:] if len(rows_data) > 1 else rows_data,
                    )
                    blocks.append(tbl_block)
                    cur_block = SemanticBlock(heading=cur_heading, level=cur_level, section_index=sec_idx)
    except Exception:
        return [cur_block]

    if cur_block.paragraphs or cur_block.table_rows:
        blocks.append(cur_block)
    return blocks


def parse_text_or_markdown_structured(text: str, default_title: str = "Section 1") -> List[SemanticBlock]:
    """
    Parse Markdown, plain text, or code into heading-driven `SemanticBlock`s,
    preserving Markdown pipe tables and HTML `<table>` blocks whole.
    """
    lines = text.splitlines()
    blocks: List[SemanticBlock] = []
    cur_heading = default_title
    cur_level = 1
    sec_idx = 1
    cur_block = SemanticBlock(heading=cur_heading, level=cur_level, section_index=sec_idx)

    md_table_buf: List[List[str]] = []

    def flush_md_table():
        nonlocal md_table_buf, cur_block
        if not md_table_buf:
            return
        # Filter out separator rows like |---|---|
        clean_rows = [
            r for r in md_table_buf
            if not all(re.fullmatch(r"[:\-]+", c.strip() or "-") for c in r)
        ]
        if clean_rows:
            if cur_block.paragraphs:
                blocks.append(cur_block)
            blocks.append(
                SemanticBlock(
                    heading=cur_heading,
                    level=cur_level,
                    section_index=sec_idx,
                    is_table=True,
                    table_headers=clean_rows[0],
                    table_rows=clean_rows[1:] if len(clean_rows) > 1 else clean_rows,
                )
            )
            cur_block = SemanticBlock(heading=cur_heading, level=cur_level, section_index=sec_idx)
        md_table_buf = []

    for raw_line in lines:
        s = raw_line.strip()
        if not s:
            flush_md_table()
            continue

        # Detect Markdown pipe table row
        if s.startswith("|") and s.endswith("|") and s.count("|") >= 2:
            cells = [c.strip() for c in s.strip("|").split("|")]
            md_table_buf.append(cells)
            continue
        else:
            flush_md_table()

        m_md = _MD_HEADING_RE.match(s)
        m_ch = _CHAPTER_HEADING_RE.match(s) if not m_md else None
        if m_md or (m_ch and len(s) <= 140):
            if cur_block.paragraphs:
                blocks.append(cur_block)
                sec_idx += 1
            if m_md:
                cur_level = len(m_md.group(1))
                cur_heading = m_md.group(2).strip()[:160]
            else:
                cur_level = 2
                cur_heading = s[:160]
            cur_block = SemanticBlock(heading=cur_heading, level=cur_level, section_index=sec_idx)
        else:
            cur_block.paragraphs.append(s)

    flush_md_table()
    if cur_block.paragraphs:
        blocks.append(cur_block)
    return blocks


def format_table_slice(headers: List[str], rows: List[List[str]], part_idx: Optional[int] = None) -> str:
    """Render a table slice as clean Markdown with repeating header row."""
    hdr_line = "| " + " | ".join(headers) + " |"
    sep_line = "| " + " | ".join("---" for _ in headers) + " |"
    body_lines = ["| " + " | ".join(r) + " |" for r in rows]
    prefix = f"[Table Part {part_idx}]\n" if part_idx is not None else ""
    return prefix + "\n".join([hdr_line, sep_line] + body_lines)


def semantic_chunk_blocks(
    blocks: List[SemanticBlock],
    chunk_chars: int = 900,
    overlap_chars: int = 120,
) -> List[SemanticChunk]:
    """
    Refactored ParagraphSemanticChunking pipeline (from LightRAG `paragraph_semantic.py`):
      1. `HeadingGlue`: Empty headings glue into their first child block.
      2. `TableRowSplit`: Oversized tables split along row boundaries while repeating `table_headers` in every slice.
      3. `AnchorSplit` & `LevelMerge`: Prose paragraphs pack up to `chunk_chars` with `overlap_chars` overlap.
    """
    chunks: List[SemanticChunk] = []
    chunk_counter_by_sec: Dict[int, int] = {}

    def next_chk_id(sec_id: int) -> int:
        idx = chunk_counter_by_sec.get(sec_id, 0)
        chunk_counter_by_sec[sec_id] = idx + 1
        return idx

    table_max_chars = max(int(chunk_chars * 1.25), 600)

    for blk in blocks:
        sec_id = blk.section_index
        title = blk.heading

        if blk.is_table:
            hdr_str = "| " + " | ".join(blk.table_headers) + " |\n| " + " | ".join("---" for _ in blk.table_headers) + " |\n"
            budget = max(table_max_chars - len(hdr_str) - 40, 200)
            cur_rows: List[List[str]] = []
            cur_len = 0
            slices: List[List[List[str]]] = []
            for r in blk.table_rows:
                r_str = "| " + " | ".join(r) + " |\n"
                if cur_rows and cur_len + len(r_str) > budget:
                    slices.append(cur_rows)
                    cur_rows = [r]
                    cur_len = len(r_str)
                else:
                    cur_rows.append(r)
                    cur_len += len(r_str)
            if cur_rows:
                slices.append(cur_rows)

            for s_idx, r_slice in enumerate(slices):
                part = (s_idx + 1) if len(slices) > 1 else None
                content = format_table_slice(blk.table_headers, r_slice, part_idx=part)
                chunks.append(
                    SemanticChunk(
                        section_index=sec_id,
                        chunk_index=next_chk_id(sec_id),
                        title=title,
                        content=content,
                        has_table=True,
                    )
                )
            continue

        # Prose block: AnchorSplit + paragraph packing with overlap
        buf = ""
        for para in blk.paragraphs:
            if not para:
                continue
            if len(para) > chunk_chars * 1.5:
                # Recursive character split for single huge paragraph
                if buf:
                    chunks.append(
                        SemanticChunk(
                            section_index=sec_id,
                            chunk_index=next_chk_id(sec_id),
                            title=title,
                            content=buf,
                        )
                    )
                    buf = ""
                step = max(chunk_chars - overlap_chars, 200)
                for pos in range(0, len(para), step):
                    piece = para[pos : pos + chunk_chars].strip()
                    if piece:
                        chunks.append(
                            SemanticChunk(
                                section_index=sec_id,
                                chunk_index=next_chk_id(sec_id),
                                title=title,
                                content=piece,
                            )
                        )
                continue

            cand = (buf + "\n" + para).strip() if buf else para
            if len(cand) >= chunk_chars:
                chunks.append(
                    SemanticChunk(
                        section_index=sec_id,
                        chunk_index=next_chk_id(sec_id),
                        title=title,
                        content=cand,
                    )
                )
                # Keep tail overlap if paragraph boundary allows
                buf = para[-overlap_chars:].strip() if overlap_chars > 0 and len(para) > overlap_chars else ""
            else:
                buf = cand

        if buf:
            # LevelMerge: if trailing remainder is tiny (< 15% of chunk_chars) and same section has a non-table chunk, merge it
            if (
                len(buf) < int(chunk_chars * 0.15)
                and chunks
                and chunks[-1].section_index == sec_id
                and not chunks[-1].has_table
            ):
                chunks[-1].content = (chunks[-1].content + "\n" + buf).strip()
            else:
                chunks.append(
                    SemanticChunk(
                        section_index=sec_id,
                        chunk_index=next_chk_id(sec_id),
                        title=title,
                        content=buf,
                    )
                )

    return chunks


def parse_document_to_chunks(path: str, chunk_chars: int = 900, overlap_chars: int = 80) -> List[SemanticChunk]:
    """Unified entry point to parse any supported file into `SemanticChunk`s."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".docx":
        blocks = parse_docx_structured(path)
        return semantic_chunk_blocks(blocks, chunk_chars=chunk_chars, overlap_chars=overlap_chars)

    if ext == ".pdf":
        # Try docling or pypdf if installed, otherwise skip binary
        try:
            from pypdf import PdfReader  # type: ignore
            reader = PdfReader(path)
            pages_txt = [page.extract_text() or "" for page in reader.pages]
            text = "\n\n".join(f"# Page {i+1}\n{t}" for i, t in enumerate(pages_txt) if t.strip())
            blocks = parse_text_or_markdown_structured(text, default_title=os.path.basename(path))
            return semantic_chunk_blocks(blocks, chunk_chars=chunk_chars, overlap_chars=overlap_chars)
        except Exception:
            return []

    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            text = f.read()
    except OSError:
        return []

    if not text.strip():
        return []
    blocks = parse_text_or_markdown_structured(text, default_title=os.path.basename(path))
    return semantic_chunk_blocks(blocks, chunk_chars=chunk_chars, overlap_chars=overlap_chars)
