"""
universal_graphrag/doc_graph.py
===============================
Pillar 2A: Unstructured Document, Specification & Code GraphRAG Engine.
Combines:
  - L0: SQLite FTS5 Chunks (`kg_text_fts` with unicode61 remove_diacritics 2)
  - L1: Entity Catalog & Section Mention Timeline (`kg_nodes`, `kg_mentions`)
  - L2: Co-occurrence & Directed Semantic Graph (`kg_edges`) + Recursive CTE Multi-Hop Traversal
  - L3: Temporal / Version State Snapshots (`kg_states`)
  - Hybrid Retriever: Multi-Plan BM25 + Weighted Reciprocal Rank Fusion (RRF) + Entity Linking
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import time
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Tuple

from .document_parser import parse_document_to_chunks
from .kernel import STOPWORDS_VI_EN, connect_db, fold, fts_phrase, vfold

PROPER_NOUN_RE = re.compile(
    r"\b([A-ZÀÁẢÃẠĂẰẮẲẴẶÂẦẤẨẪẬĐÈÉẺẼẸÊỀẾỂỄỆÌÍỈĨỊÒÓỎÕỌÔỒỐỔỖỘƠỜỚỞỠỢÙÚỦŨỤƯỪỨỬỮỰỲÝỶỸỴ]"
    r"[a-zàáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ0-9_]*"
    r"(?:\s+[A-ZÀÁẢÃẠĂẰẮẲẴẶÂẦẤẨẪẬĐÈÉẺẼẸÊỀẾỂỄỆÌÍỈĨỊÒÓỎÕỌÔỒỐỔỖỘƠỜỚỞỠỢÙÚỦŨỤƯỪỨỬỮỰỲÝỶỸỴ]"
    r"[a-zàáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ0-9_]*){1,3})\b"
)

HEADING_RE = re.compile(
    r"^(?:#{1,4}\s+.+|(?:Chương|CHƯƠNG|Phần|PHẦN|Mục|MỤC|Điều|ĐIỀU|Section|Chapter)\s+\d+.*|(?:class|def)\s+[A-Za-z_]\w*.*)",
    re.MULTILINE,
)

SENT_START = set('.!?…"“”\'‘’:;([{—–-\n\r\t')
BAD_FIRST = {
    "ta", "ngươi", "hắn", "y", "nàng", "cô", "lão", "bọn", "chúng", "các", "những", "mọi", "này", "đó", "kia",
    "nhưng", "và", "nếu", "khi", "lúc", "rồi", "thì", "là", "có", "không", "đây", "đấy", "vì", "nên", "để",
    "chỉ", "còn", "đã", "sẽ", "đang", "cũng", "lại", "vậy", "thế", "sao", "ai", "gì", "nào", "một", "hai",
    "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín", "mười", "trăm", "ngàn", "nghìn", "vạn", "ức", "chương",
    "người", "ông", "bà", "anh", "chị", "em", "con", "cháu", "ngài", "mình", "tôi", "chàng", "thiếp",
    "the", "this", "that", "these", "those", "when", "where", "while", "after", "before", "however", "therefore",
}
WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


def capital_runs(text: str):
    """Yield (run_text, is_sentence_initial) for 2-4 consecutive capitalized words (ported from trach_nhat_kg_builder.py)."""
    words = [(m.group(0), m.start(), m.end()) for m in WORD_RE.finditer(text)]
    i, n = 0, len(words)
    while i < n:
        w, s, e = words[i]
        if not w[0].isupper():
            i += 1
            continue
        j = i
        while j + 1 < n and words[j + 1][0][0].isupper() and text[words[j][2] : words[j + 1][1]] == " ":
            j += 1
        k = i
        if j - k + 1 >= 2 and w.lower() in BAD_FIRST:
            k += 1
        run_len = j - k + 1
        if 2 <= run_len <= 4:
            rs, re_ = words[k][1], words[j][2]
            p = rs - 1
            while p >= 0 and text[p] == " ":
                p -= 1
            init = (k > i) or (p < 0) or (text[p] in SENT_START)
            yield text[rs:re_], init
        i = j + 1


def read_text_from_file(path: str) -> str:
    """Extract plain text from text/markdown/code files or .docx archives."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".docx":
        try:
            with zipfile.ZipFile(path, "r") as z:
                xml_content = z.read("word/document.xml")
            tree = ET.fromstring(xml_content)
            paragraphs = []
            for p in tree.iter():
                if p.tag.endswith("}t") and p.text:
                    paragraphs.append(p.text)
                elif p.tag.endswith("}p"):
                    paragraphs.append("\n")
            return "".join(paragraphs)
        except Exception:
            return ""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


class DocGraphEngine:
    """In-process Document & Code GraphRAG Engine over unified SQLite."""

    def __init__(
        self,
        db_path: str,
        profile: Optional[Dict[str, Any]] = None,
        con: Optional[sqlite3.Connection] = None,
    ):
        self.db_path = db_path
        self.con = con if con is not None else connect_db(db_path)
        self.profile = profile or {}
        self.ent_by_key: Dict[str, int] = {}
        self.ent_info: Dict[int, sqlite3.Row] = {}
        self.mcount: Dict[int, int] = {}
        self.max_key_words: int = 1
        self._df_cache: Dict[str, int] = {}
        self.reload_entity_index()

    def reload_entity_index(self) -> None:
        """Load all graph nodes into an in-memory longest-match lookup table."""
        self.ent_by_key.clear()
        self.ent_info.clear()
        self._df_cache.clear()
        rows = self.con.execute(
            "SELECT node_id, name, alias, node_type, first_doc_id, first_section, metadata, source FROM kg_nodes"
        ).fetchall()
        mcount = {
            r[0]: r[1]
            for r in self.con.execute("SELECT node_id, COALESCE(SUM(count), 0) FROM kg_mentions GROUP BY node_id")
        }
        for r in sorted(rows, key=lambda x: mcount.get(x["node_id"], 0)):
            nid = r["node_id"]
            self.ent_info[nid] = r
            names = [r["name"]] + [a.strip() for a in re.split(r"[/,;]", r["alias"] or "") if a.strip()]
            for nm in names:
                k = fold(nm)
                if k and len(k) >= 2:
                    self.ent_by_key[k] = nid
        self.mcount = mcount
        self.max_key_words = max((len(k.split()) for k in self.ent_by_key), default=1)

    # ------------------------------------------------------------------ Ingestion & Mining
    def split_into_sections_and_chunks(
        self, text: str, default_title: str, chunk_size: int = 900
    ) -> List[Tuple[int, str, int, str]]:
        """
        Split text into (section_no, section_title, chunk_no, chunk_text).
        Detects Markdown headings, Chapter/Điều headings, or code class/def blocks.
        """
        lines = text.splitlines()
        sections: List[Tuple[str, List[str]]] = []
        cur_title = default_title
        cur_buf: List[str] = []

        for line in lines:
            stripped = line.strip()
            if HEADING_RE.match(stripped) and len(stripped) < 140:
                if cur_buf:
                    sections.append((cur_title, cur_buf))
                    cur_buf = []
                cur_title = re.sub(r"^#+\s*", "", stripped).strip()
            cur_buf.append(line)
        if cur_buf:
            sections.append((cur_title, cur_buf))

        out: List[Tuple[int, str, int, str]] = []
        for sec_idx, (sec_title, sec_lines) in enumerate(sections, start=1):
            sec_text = "\n".join(sec_lines).strip()
            if not sec_text:
                continue
            paragraphs = [p.strip() for p in re.split(r"\n\s*\n", sec_text) if p.strip()]
            chunk_no = 1
            buf = ""
            for p in paragraphs:
                if len(buf) + len(p) + 1 <= chunk_size:
                    buf = f"{buf}\n{p}".strip() if buf else p
                else:
                    if buf:
                        out.append((sec_idx, sec_title, chunk_no, buf))
                        chunk_no += 1
                    while len(p) > chunk_size:
                        out.append((sec_idx, sec_title, chunk_no, p[:chunk_size]))
                        chunk_no += 1
                        p = p[chunk_size:].strip()
                    buf = p
            if buf:
                out.append((sec_idx, sec_title, chunk_no, buf))
        return out

    def ingest_document(
        self,
        path: str,
        category: str = "general",
        task_domain: str = "general",
        chunk_size: int = 900,
        mine_entities: bool = True,
    ) -> Dict[str, Any]:
        """Ingest a single document or code file into FTS5 and automatically mine entities & co-occurrence edges."""
        abs_path = os.path.abspath(path)
        text = read_text_from_file(abs_path)
        if not text.strip():
            return {"path": abs_path, "status": "skipped_empty", "chunks": 0}

        raw_bytes = text.encode("utf-8", errors="replace")
        sha = hashlib.sha256(raw_bytes).hexdigest()
        st = os.stat(abs_path)
        title = os.path.basename(abs_path)

        cur = self.con.cursor()
        existing = cur.execute("SELECT doc_id FROM doc_source WHERE path = ?", (abs_path,)).fetchone()
        if existing:
            doc_id = existing["doc_id"]
            cur.execute("DELETE FROM kg_text_fts WHERE CAST(doc_id AS INTEGER) = ?", (doc_id,))
            cur.execute("DELETE FROM kg_mentions WHERE doc_id = ?", (doc_id,))
            cur.execute(
                "UPDATE doc_source SET title=?, category=?, task_domain=?, sha256=?, size=?, mtime=?, ingested_at=? WHERE doc_id=?",
                (title, category, task_domain, sha, st.st_size, st.st_mtime, dt.datetime.now().isoformat(timespec="seconds"), doc_id),
            )
        else:
            cur.execute(
                "INSERT INTO doc_source(path, title, category, task_domain, sha256, size, mtime, chunk_count, ingested_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)",
                (abs_path, title, category, task_domain, sha, st.st_size, st.st_mtime, dt.datetime.now().isoformat(timespec="seconds")),
            )
            doc_id = int(cur.lastrowid)

        sem_chunks = parse_document_to_chunks(abs_path, chunk_chars=chunk_size)
        if sem_chunks:
            chunks = [(c.section_index, c.title, c.chunk_index + 1, c.content) for c in sem_chunks]
        else:
            chunks = self.split_into_sections_and_chunks(text, default_title=title, chunk_size=chunk_size)
        cur.executemany(
            "INSERT INTO kg_text_fts(doc_id, section_no, title, chunk_no, content) VALUES (?, ?, ?, ?, ?)",
            [(doc_id, sec_no, sec_title, chk_no, content) for sec_no, sec_title, chk_no, content in chunks],
        )
        cur.execute("UPDATE doc_source SET chunk_count = ? WHERE doc_id = ?", (len(chunks), doc_id))

        entities_added = 0
        edges_added = 0
        if mine_entities:
            entities_added, edges_added = self._mine_chunks_for_doc(cur, doc_id, chunks)

        self.con.commit()
        self.reload_entity_index()
        return {
            "doc_id": doc_id,
            "path": abs_path,
            "title": title,
            "chunks": len(chunks),
            "entities_touched": entities_added,
            "edges_touched": edges_added,
            "status": "ingested",
        }

    def ingest_directory(
        self,
        root_dir: str,
        extensions: Optional[List[str]] = None,
        max_files: int = 500,
        chunk_size: int = 900,
    ) -> Dict[str, Any]:
        """Batch ingest all text/code/markdown documents in a directory."""
        allowed = {
            e.lower()
            for e in (extensions or [".md", ".txt", ".py", ".rst", ".docx", ".json", ".sql"])
        }
        skip_dirs = set(self.profile.get("skip_dirs", [".git", "__pycache__", ".venv", "node_modules"]))
        ingested = []
        for dirpath, dirnames, filenames in os.walk(os.path.abspath(root_dir)):
            dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith(".git")]
            for fname in filenames:
                if len(ingested) >= max_files:
                    break
                ext = os.path.splitext(fname)[1].lower()
                if ext in allowed:
                    res = self.ingest_document(os.path.join(dirpath, fname), chunk_size=chunk_size, mine_entities=True)
                    if res["status"] == "ingested":
                        ingested.append(res)
        return {
            "root_dir": os.path.abspath(root_dir),
            "documents_ingested": len(ingested),
            "total_chunks": sum(r["chunks"] for r in ingested),
        }

    def _mine_chunks_for_doc(
        self, cur: sqlite3.Cursor, doc_id: int, chunks: List[Tuple[int, str, int, str]]
    ) -> Tuple[int, int]:
        """Extract domain entities and build co-occurrence graph edges across chunks."""
        patterns = [
            (p["type"], re.compile(p["regex"]))
            for p in self.profile.get("entity_patterns", [])
            if "regex" in p
        ]

        chunk_entities: List[Tuple[int, List[Tuple[str, str]]]] = []
        entity_freq: Counter = Counter()
        entity_type_map: Dict[str, str] = {}

        for sec_no, sec_title, chk_no, content in chunks:
            found_in_chunk: Dict[str, str] = {}
            # 1. Domain regex patterns
            for etype, pat in patterns:
                for m in pat.finditer(content):
                    val = (m.group(1) if m.lastindex else m.group(0)).strip()
                    if len(val) >= 2:
                        found_in_chunk[val] = etype
                        entity_type_map.setdefault(val, etype)

            # 2. Multi-word Proper Nouns (sentence-initial aware via capital_runs)
            for phrase, is_init in capital_runs(content):
                words = phrase.split()
                if not all(fold(w) in STOPWORDS_VI_EN for w in words):
                    found_in_chunk.setdefault(phrase, "CONCEPT")
                    entity_type_map.setdefault(phrase, "CONCEPT")
                    if not is_init:
                        entity_freq[phrase] += 1  # Boost mid-sentence proper nouns

            items = list(found_in_chunk.items())
            for name, _ in items:
                entity_freq[name] += 1
            chunk_entities.append((sec_no, items))

        # Keep entities that appear >= 1 time if domain pattern or >= 2 times if general proper noun
        valid_entities = {
            name
            for name, cnt in entity_freq.items()
            if cnt >= 2 or entity_type_map.get(name) != "CONCEPT"
        }

        name_to_id: Dict[str, int] = {}
        for name in valid_entities:
            etype = entity_type_map.get(name, "ENTITY")
            cur.execute(
                "INSERT INTO kg_nodes(node_type, name, first_doc_id, first_section, source) "
                "VALUES (?, ?, ?, 1, 'auto') ON CONFLICT(name) DO NOTHING",
                (etype, name, doc_id),
            )
            row = cur.execute("SELECT node_id FROM kg_nodes WHERE name = ?", (name,)).fetchone()
            if row:
                name_to_id[name] = row[0]

        mention_counts: Counter = Counter()
        cooccur_counts: Counter = Counter()
        first_cooccur_sec: Dict[Tuple[int, int], int] = {}

        for sec_no, items in chunk_entities:
            nids = sorted({name_to_id[nm] for nm, _ in items if nm in name_to_id})
            for nid in nids:
                mention_counts[(nid, sec_no)] += 1
            for i in range(len(nids)):
                for j in range(i + 1, len(nids)):
                    a, b = nids[i], nids[j]
                    cooccur_counts[(a, b)] += 1
                    cooccur_counts[(b, a)] += 1
                    first_cooccur_sec.setdefault((a, b), sec_no)
                    first_cooccur_sec.setdefault((b, a), sec_no)

        for (nid, sec_no), cnt in mention_counts.items():
            cur.execute(
                "INSERT INTO kg_mentions(node_id, doc_id, section_no, count) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(node_id, doc_id, section_no) DO UPDATE SET count = count + excluded.count",
                (nid, doc_id, sec_no, cnt),
            )

        for (a, b), w in cooccur_counts.items():
            sec_no = first_cooccur_sec[(a, b)]
            cur.execute(
                "INSERT INTO kg_edges(source_node_id, target_node_id, relation_type, doc_id, section_no, weight, source) "
                "VALUES (?, ?, 'CO_OCCURS', ?, ?, ?, 'auto') "
                "ON CONFLICT(source_node_id, target_node_id, relation_type) DO UPDATE SET weight = weight + excluded.weight",
                (a, b, doc_id, sec_no, float(w)),
            )

        return len(name_to_id), len(cooccur_counts) // 2

    # ------------------------------------------------------------------ Enrichment API
    def upsert_entity(
        self,
        name: str,
        node_type: str = "ENTITY",
        alias: str = "",
        metadata: Optional[Dict[str, Any]] = None,
        doc_id: int = 1,
        section_no: int = 1,
        source: str = "agy",
    ) -> int:
        """Create or update an entity node in the knowledge graph."""
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        cur = self.con.cursor()
        cur.execute(
            """
            INSERT INTO kg_nodes(node_type, name, alias, first_doc_id, first_section, metadata, source)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                node_type = excluded.node_type,
                alias = CASE WHEN excluded.alias != '' THEN excluded.alias ELSE kg_nodes.alias END,
                metadata = excluded.metadata,
                source = excluded.source
            """,
            (node_type, name, alias, doc_id, section_no, meta_json, source),
        )
        self.con.commit()
        nid = cur.execute("SELECT node_id FROM kg_nodes WHERE name = ?", (name,)).fetchone()[0]
        self.reload_entity_index()
        return int(nid)

    def upsert_relation(
        self,
        source_name: str,
        target_name: str,
        relation_type: str,
        weight: float = 1.0,
        description: str = "",
        doc_id: int = 1,
        section_no: int = 1,
        source: str = "agy",
    ) -> None:
        """Create or update a typed semantic relation edge between two entities."""
        src_id = self.resolve(source_name) or self.upsert_entity(source_name, source=source)
        dst_id = self.resolve(target_name) or self.upsert_entity(target_name, source=source)
        meta_json = json.dumps({"desc": description}, ensure_ascii=False)
        self.con.execute(
            """
            INSERT INTO kg_edges(source_node_id, target_node_id, relation_type, doc_id, section_no, weight, metadata, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_node_id, target_node_id, relation_type) DO UPDATE SET
                weight = excluded.weight,
                metadata = excluded.metadata,
                source = excluded.source
            """,
            (src_id, dst_id, relation_type, doc_id, section_no, weight, meta_json, source),
        )
        self.con.commit()

    def import_enrichment(self, path_or_dir: str) -> Dict[str, int]:
        """
        Import JSON enrichment files produced by AGY subagents (ported from trach_nhat_kg_builder.py).
        Supports: entities, relations, states, and hierarchical summaries (section/arc/book).
        """
        files = []
        if os.path.isdir(path_or_dir):
            for dp, _, fns in os.walk(path_or_dir):
                for fn in sorted(fns):
                    if fn.endswith(".json"):
                        files.append(os.path.join(dp, fn))
        elif os.path.isfile(path_or_dir):
            files.append(path_or_dir)

        counts = {"files": 0, "entities": 0, "relations": 0, "states": 0, "summaries": 0}
        cur = self.con.cursor()
        for fp in files:
            try:
                with open(fp, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                continue
            items = data if isinstance(data, list) else [data]
            counts["files"] += 1
            for rec in items:
                if not isinstance(rec, dict):
                    continue
                doc_id = int(rec.get("doc_id", 1))
                sec_no = int(rec.get("section", rec.get("chapter", 1)))
                for ent in rec.get("entities", []):
                    if isinstance(ent, dict) and ent.get("name"):
                        self.upsert_entity(
                            name=ent["name"],
                            node_type=ent.get("type", "ENTITY").upper(),
                            alias=ent.get("alias", ""),
                            metadata={"desc": ent.get("desc", "")},
                            doc_id=doc_id,
                            section_no=sec_no,
                            source="agy",
                        )
                        counts["entities"] += 1
                for rel in rec.get("relations", []):
                    if isinstance(rel, dict) and rel.get("source") and rel.get("target"):
                        self.upsert_relation(
                            source_name=rel["source"],
                            target_name=rel["target"],
                            relation_type=rel.get("type", "RELATED_TO").upper(),
                            weight=float(rel.get("weight", 1.0)),
                            description=rel.get("desc", ""),
                            doc_id=doc_id,
                            section_no=sec_no,
                            source="agy",
                        )
                        counts["relations"] += 1
                for st in rec.get("states", []):
                    if isinstance(st, dict) and st.get("entity") and st.get("type"):
                        nid = self.resolve(st["entity"]) or self.upsert_entity(st["entity"], source="agy")
                        cur.execute(
                            "INSERT INTO kg_states(node_id, state_type, state_value, doc_id, section_start, description) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (
                                nid,
                                st["type"].upper(),
                                json.dumps(st.get("value", ""), ensure_ascii=False),
                                doc_id,
                                sec_no,
                                st.get("desc", ""),
                            ),
                        )
                        counts["states"] += 1
                if rec.get("summary"):
                    lvl = rec.get("level", "section")
                    ref = int(rec.get("ref", sec_no))
                    title = rec.get("title", f"Sec {sec_no}")
                    cur.execute(
                        "INSERT OR REPLACE INTO kg_hier_summaries(level, ref, doc_id, start_section, end_section, title, summary, source) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, 'agy')",
                        (lvl, ref, doc_id, sec_no, int(rec.get("end_section", sec_no)), title, rec["summary"]),
                    )
                    cur.execute(
                        "INSERT INTO kg_summary_fts(content, level, ref, doc_id, start_sec, end_sec, title) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (rec["summary"], lvl, ref, doc_id, sec_no, int(rec.get("end_section", sec_no)), title),
                    )
                    counts["summaries"] += 1
        self.recompute_state_ends()
        self.con.commit()
        self.reload_entity_index()
        return counts

    def recompute_state_ends(self) -> None:
        """Auto-compute `section_end` for temporal states when a subsequent state of the same type starts (refactored from `trach_nhat_kg_builder.py`)."""
        rows = self.con.execute(
            "SELECT state_id, node_id, state_type, doc_id, section_start FROM kg_states "
            "ORDER BY node_id, state_type, doc_id, section_start"
        ).fetchall()
        prev = None
        for r in rows:
            if (
                prev
                and prev["node_id"] == r["node_id"]
                and prev["state_type"] == r["state_type"]
                and prev["doc_id"] == r["doc_id"]
            ):
                end_sec = max(prev["section_start"], r["section_start"] - 1)
                self.con.execute("UPDATE kg_states SET section_end = ? WHERE state_id = ?", (end_sec, prev["state_id"]))
            prev = r

    def get_entity_snapshot(self, name_or_id: Any, section_no: int = 999999, doc_id: Optional[int] = None) -> Dict[str, Any]:
        """Retrieve exact temporal state snapshot and active relations for an entity at `section_no` (refactored from `trach_nhat_master_graph.py`)."""
        nid = name_or_id if isinstance(name_or_id, int) else self.resolve(str(name_or_id))
        if nid is None:
            return {"error": f"Entity '{name_or_id}' not found"}
        info = self.ent_info.get(nid) or self.con.execute("SELECT * FROM kg_nodes WHERE node_id = ?", (nid,)).fetchone()
        sql_st = (
            "SELECT state_type, state_value, description, section_start, section_end FROM kg_states "
            "WHERE node_id = ? AND section_start <= ? AND (section_end >= ? OR section_end IS NULL)"
        )
        args_st: List[Any] = [nid, section_no, section_no]
        if doc_id is not None:
            sql_st += " AND doc_id = ?"
            args_st.append(doc_id)
        sql_st += " ORDER BY section_start DESC"
        states_dict: Dict[str, Any] = {}
        for row in self.con.execute(sql_st, args_st).fetchall():
            stype = row["state_type"]
            if stype not in states_dict:
                try:
                    val = json.loads(row["state_value"])
                except Exception:
                    val = row["state_value"]
                states_dict[stype] = {"value": val, "desc": row["description"], "from": row["section_start"], "to": row["section_end"]}

        rels = self.con.execute(
            "SELECT e.relation_type, n.name AS target_name, n.node_type AS target_type, e.weight, e.metadata "
            "FROM kg_edges e JOIN kg_nodes n ON e.target_node_id = n.node_id "
            "WHERE e.source_node_id = ? AND e.section_no <= ? AND (e.end_section >= ? OR e.end_section IS NULL)",
            (nid, section_no, section_no),
        ).fetchall()
        return {
            "node_id": nid,
            "entity": info["name"],
            "type": info["node_type"],
            "section_no": section_no,
            "states": states_dict,
            "active_relations": [
                {
                    "relation": r["relation_type"],
                    "target": r["target_name"],
                    "target_type": r["target_type"],
                    "weight": r["weight"],
                    "meta": json.loads(r["metadata"]) if r["metadata"] else {},
                }
                for r in rels
            ],
        }

    def upsert_axiom(
        self,
        axiom_id: str,
        domain_scope: str,
        title: str,
        rule_condition: Dict[str, Any],
        inference_action: Dict[str, Any],
        description: str = "",
        citation_doc_id: int = 1,
        citation_section: int = 1,
    ) -> None:
        """Register a domain invariant / axiom rule (refactored from `trach_nhat_master_graph.py`)."""
        self.con.execute(
            "INSERT OR REPLACE INTO kg_axioms(axiom_id, domain_scope, title, rule_condition, inference_action, citation_doc_id, citation_section, description) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                axiom_id,
                domain_scope,
                title,
                json.dumps(rule_condition, ensure_ascii=False),
                json.dumps(inference_action, ensure_ascii=False),
                citation_doc_id,
                citation_section,
                description,
            ),
        )
        self.con.commit()

    def evaluate_axioms(self, section_no: int = 999999, domain_scope: Optional[str] = None) -> List[Dict[str, Any]]:
        """Evaluate active domain axioms up to `section_no`."""
        sql = "SELECT axiom_id, domain_scope, title, rule_condition, inference_action, description FROM kg_axioms WHERE citation_section <= ?"
        args: List[Any] = [section_no]
        if domain_scope:
            sql += " AND domain_scope = ?"
            args.append(domain_scope)
        sql += " ORDER BY citation_section ASC"
        out = []
        for r in self.con.execute(sql, args).fetchall():
            out.append({
                "id": r["axiom_id"],
                "scope": r["domain_scope"],
                "title": r["title"],
                "condition": json.loads(r["rule_condition"]),
                "inference": json.loads(r["inference_action"]),
                "desc": r["description"],
            })
        return out

    def timeline(self, name: str, section_from: int = 1, section_to: int = 999999, buckets: int = 15) -> Dict[str, Any]:
        """Compute mention density histogram across sections/documents (refactored from `trach_nhat_memory.py`)."""
        nid = self.resolve(name)
        if nid is None:
            return {"error": f"Entity '{name}' not found"}
        rows = self.con.execute(
            "SELECT section_no, SUM(count) AS c FROM kg_mentions WHERE node_id = ? AND section_no BETWEEN ? AND ? "
            "GROUP BY section_no ORDER BY section_no",
            (nid, section_from, section_to),
        ).fetchall()
        if not rows:
            return {"name": self.ent_info[nid]["name"], "sections_present": 0, "histogram": []}
        min_s, max_s = rows[0]["section_no"], rows[-1]["section_no"]
        size = max(1, (max_s - min_s + 1) // max(1, buckets))
        hist: Dict[int, int] = {}
        for r in rows:
            b = min_s + ((r["section_no"] - min_s) // size) * size
            hist[b] = hist.get(b, 0) + r["c"]
        return {
            "name": self.ent_info[nid]["name"],
            "sections_present": len(rows),
            "histogram": [(f"{b}-{b + size - 1}", c) for b, c in sorted(hist.items())],
        }

    def relation(self, a: str, b: str, k: int = 6) -> Dict[str, Any]:
        """Find shared sections, edges, and co-occurring passages between two entities (refactored from `trach_nhat_memory.py`)."""
        ia, ib = self.resolve(a), self.resolve(b)
        if ia is None or ib is None:
            return {"error": f"Entity not found: {a if ia is None else b}"}
        shared = self.con.execute(
            "SELECT m1.doc_id, m1.section_no, m1.count + m2.count AS c FROM kg_mentions m1 "
            "JOIN kg_mentions m2 ON m1.doc_id = m2.doc_id AND m1.section_no = m2.section_no "
            "WHERE m1.node_id = ? AND m2.node_id = ? ORDER BY c DESC LIMIT 30",
            (ia, ib),
        ).fetchall()
        edges = self.con.execute(
            "SELECT relation_type, section_no, weight, metadata, source FROM kg_edges "
            "WHERE (source_node_id = ? AND target_node_id = ?) OR (source_node_id = ? AND target_node_id = ?) "
            "ORDER BY weight DESC",
            (ia, ib, ib, ia),
        ).fetchall()
        na, nb = self.ent_info[ia]["name"], self.ent_info[ib]["name"]
        passages = [dict(r) for r in self._fts_query(f"{fts_phrase(na)} AND {fts_phrase(nb)}", k)]
        return {
            "a": na,
            "b": nb,
            "shared_sections": [{"doc_id": r["doc_id"], "section_no": r["section_no"], "mentions": r["c"]} for r in shared],
            "edges": [
                {
                    "type": e["relation_type"],
                    "section_no": e["section_no"],
                    "weight": e["weight"],
                    "source": e["source"],
                    "desc": (json.loads(e["metadata"]) or {}).get("desc", "") if e["metadata"] else "",
                }
                for e in edges
            ],
            "passages": [
                {"doc_id": p["doc_id"], "section_no": p["section_no"], "title": p["title"], "text": p["content"]}
                for p in passages
            ],
        }

    # ------------------------------------------------------------------ Entity Linking & Recursive CTE
    def link_entities(self, text: str) -> List[int]:
        """Longest-match entity linker (diacritic-insensitive)."""
        found: List[int] = []
        for seg in re.split(r"[,.;:!?()\[\]\"“”'\n]+", text or ""):
            words = fold(seg).split()
            i = 0
            while i < len(words):
                hit = None
                for n in range(min(self.max_key_words, len(words) - i), 0, -1):
                    k = " ".join(words[i : i + n])
                    if k in self.ent_by_key:
                        hit = (n, self.ent_by_key[k])
                        break
                if hit:
                    if hit[1] not in found:
                        found.append(hit[1])
                    i += hit[0]
                else:
                    i += 1
        return found

    def resolve(self, name: str) -> Optional[int]:
        """Resolve an entity name or alias to its node_id."""
        k = fold(name)
        if k in self.ent_by_key:
            return self.ent_by_key[k]
        ids = self.link_entities(name)
        return ids[0] if ids else None

    def multi_hop_neighbors(self, name_or_id: Any, max_hops: int = 2, limit: int = 25) -> List[Dict[str, Any]]:
        """Recursive CTE multi-hop graph traversal (< 1ms)."""
        nid = name_or_id if isinstance(name_or_id, int) else self.resolve(str(name_or_id))
        if nid is None:
            return []
        sql = """
        WITH RECURSIVE graph_walk(node_id, target_id, relation_type, hop, path_names, weight) AS (
            SELECT
                e.source_node_id,
                e.target_node_id,
                e.relation_type,
                1 AS hop,
                n1.name || ' -[' || e.relation_type || ']-> ' || n2.name AS path_names,
                e.weight
            FROM kg_edges e
            JOIN kg_nodes n1 ON n1.node_id = e.source_node_id
            JOIN kg_nodes n2 ON n2.node_id = e.target_node_id
            WHERE e.source_node_id = ?

            UNION ALL

            SELECT
                gw.node_id,
                e.target_node_id,
                e.relation_type,
                gw.hop + 1,
                gw.path_names || ' -[' || e.relation_type || ']-> ' || n2.name,
                gw.weight * e.weight
            FROM graph_walk gw
            JOIN kg_edges e ON e.source_node_id = gw.target_id
            JOIN kg_nodes n2 ON n2.node_id = e.target_node_id
            WHERE gw.hop < ? AND e.target_node_id != gw.node_id
        )
        SELECT DISTINCT target_id, n.name AS target_name, n.node_type, relation_type, hop, path_names, weight
        FROM graph_walk gw
        JOIN kg_nodes n ON n.node_id = gw.target_id
        ORDER BY hop ASC, weight DESC
        LIMIT ?;
        """
        return [dict(r) for r in self.con.execute(sql, (nid, max_hops, limit)).fetchall()]

    # ------------------------------------------------------------------ Hybrid BM25 + Weighted RRF Search
    def _df(self, term: str) -> int:
        if term in self._df_cache:
            return self._df_cache[term]
        toks = [vfold(t) for t in term.split() if t.strip()]
        dfs = []
        for t in toks:
            r = self.con.execute("SELECT doc FROM kg_text_vocab WHERE term = ?", (t,)).fetchone()
            dfs.append(r[0] if r else 0)
        val = min(dfs) if dfs else 0
        if len(toks) > 1 and val > 0:
            if not self.con.execute(
                "SELECT 1 FROM kg_text_fts WHERE kg_text_fts MATCH ? LIMIT 1", (fts_phrase(term),)
            ).fetchone():
                val = 0
        self._df_cache[term] = val
        return val

    def _fts_query(self, match_expr: str, k: int, doc_id: Optional[int] = None) -> List[sqlite3.Row]:
        sql = (
            "SELECT CAST(doc_id AS INTEGER) AS doc_id, CAST(section_no AS INTEGER) AS section_no, "
            "title, CAST(chunk_no AS INTEGER) AS chunk_no, content, bm25(kg_text_fts) AS score "
            "FROM kg_text_fts WHERE kg_text_fts MATCH ?"
        )
        args: List[Any] = [match_expr]
        if doc_id is not None:
            sql += " AND CAST(doc_id AS INTEGER) = ?"
            args.append(doc_id)
        sql += " ORDER BY score LIMIT ?"
        args.append(k)
        try:
            return self.con.execute(sql, args).fetchall()
        except sqlite3.OperationalError:
            return []

    def _ent_expr(self, nid: int) -> str:
        info = self.ent_info[nid]
        names = [info["name"]] + [a.strip() for a in re.split(r"[/,;]", info["alias"] or "") if a.strip()]
        valid = [n for n in names if len(n) >= 2] or [info["name"]]
        if len(valid) == 1:
            return fts_phrase(valid[0])
        return "(" + " OR ".join(fts_phrase(v) for v in valid[:3]) + ")"

    def search(
        self,
        query: str,
        k: int = 8,
        doc_id: Optional[int] = None,
        entity_ids: Optional[List[int]] = None,
    ) -> List[Dict[str, Any]]:
        """Multi-plan BM25 search fused with Weighted Reciprocal Rank Fusion (RRF)."""
        ents = entity_ids if entity_ids is not None else self.link_entities(query)
        ent_words = set()
        for nid in ents:
            info = self.ent_info[nid]
            for nm in [info["name"]] + [a for a in re.split(r"[/,;]", info["alias"] or "") if a.strip()]:
                ent_words.update(fold(nm).split())

        toks = re.findall(r"[^\W\d_]+", query, flags=re.UNICODE)
        kws = [t for t in toks if fold(t) not in STOPWORDS_VI_EN and fold(t) not in ent_words and len(t) > 1]
        uniq_kws = list(dict.fromkeys(kws))
        by_rarity = sorted([t for t in uniq_kws if self._df(t) > 0], key=self._df)
        unig = [fts_phrase(t) for t in by_rarity]

        # Adjacent bigrams
        phrases = []
        for a, b in zip(toks, toks[1:]):
            fa, fb = fold(a), fold(b)
            if fa in ent_words or fb in ent_words or (fa in STOPWORDS_VI_EN and fb in STOPWORDS_VI_EN):
                continue
            ph = f"{a} {b}"
            if 0 < self._df(ph) < 4000 and ph not in phrases:
                phrases.append(ph)
        bigr = [fts_phrase(p) for p in sorted(phrases, key=self._df)[:6]]
        ent_q = [self._ent_expr(n) for n in ents[:3]]

        plans: List[Tuple[str, float]] = []
        if len(ents) >= 2:
            p_pair = f"{ent_q[0]} AND {ent_q[1]}"
            if unig:
                plans.append((f"{p_pair} AND (" + " OR ".join(unig[:4]) + ")", 1.6))
            plans.append((p_pair, 1.3))
        if ent_q and (bigr or unig):
            plans.append((" AND ".join(ent_q) + " AND (" + " OR ".join(bigr or unig[:4]) + ")", 1.2))
            plans.append((ent_q[0] + " AND (" + " OR ".join(bigr or unig[:4]) + ")", 1.0))
        if len(by_rarity) >= 2:
            plans.append((" AND ".join(fts_phrase(t) for t in by_rarity[:3]), 1.0))
        if bigr:
            plans.append((" OR ".join(bigr), 0.85))
        if ent_q:
            plans.append((" OR ".join(ent_q), 0.9))
        if unig:
            plans.append((" OR ".join(unig[:6]), 0.45))

        fused: Dict[Tuple[int, int, int], Dict[str, Any]] = {}
        for match_expr, weight in plans:
            for rank, r in enumerate(self._fts_query(match_expr, 25, doc_id=doc_id)):
                key = (r["doc_id"], r["section_no"], r["chunk_no"])
                d = fused.get(key)
                if d is None:
                    d = fused[key] = {
                        "doc_id": r["doc_id"],
                        "section_no": r["section_no"],
                        "chunk_no": r["chunk_no"],
                        "title": r["title"],
                        "text": r["content"],
                        "score": 0.0,
                    }
                d["score"] += weight / (20 + rank)

        out = sorted(fused.values(), key=lambda x: -x["score"])[:k]
        for d in out:
            d["score"] = round(d["score"], 4)
        return out

    def entity_card(self, name_or_id: Any, top: int = 10) -> Dict[str, Any]:
        """Return full entity profile: mentions, co-occurrences, semantic relations, and multi-hop paths."""
        nid = name_or_id if isinstance(name_or_id, int) else self.resolve(str(name_or_id))
        if nid is None:
            return {"error": f"Entity '{name_or_id}' not found"}
        info = self.ent_info.get(nid) or self.con.execute("SELECT * FROM kg_nodes WHERE node_id = ?", (nid,)).fetchone()
        span = self.con.execute(
            "SELECT COUNT(DISTINCT doc_id), COUNT(*), COALESCE(SUM(count), 0) FROM kg_mentions WHERE node_id = ?",
            (nid,),
        ).fetchone()
        co = self.con.execute(
            "SELECT n.name, e.weight, e.doc_id, e.section_no FROM kg_edges e "
            "JOIN kg_nodes n ON n.node_id = e.target_node_id "
            "WHERE e.source_node_id = ? AND e.relation_type = 'CO_OCCURS' ORDER BY e.weight DESC LIMIT ?",
            (nid, top),
        ).fetchall()
        sem = self.con.execute(
            "SELECT e.relation_type, n.name AS other, e.weight, e.metadata, 'out' AS dir FROM kg_edges e "
            "JOIN kg_nodes n ON n.node_id = e.target_node_id WHERE e.source_node_id = ? AND e.relation_type != 'CO_OCCURS' "
            "UNION ALL "
            "SELECT e.relation_type, n.name AS other, e.weight, e.metadata, 'in' AS dir FROM kg_edges e "
            "JOIN kg_nodes n ON n.node_id = e.source_node_id WHERE e.target_node_id = ? AND e.relation_type != 'CO_OCCURS' "
            "LIMIT 30",
            (nid, nid),
        ).fetchall()
        return {
            "node_id": nid,
            "name": info["name"],
            "type": info["node_type"],
            "alias": info["alias"],
            "docs_present": span[0],
            "sections_present": span[1],
            "total_mentions": span[2],
            "top_cooccurring": [{"name": r[0], "weight": int(r[1]), "doc_id": r[2], "section": r[3]} for r in co],
            "semantic_relations": [
                {
                    "type": r[0],
                    "other": r[1],
                    "dir": r[4],
                    "weight": r[2],
                    "desc": (json.loads(r[3]) or {}).get("desc", "") if r[3] else "",
                }
                for r in sem
            ],
        }

    def context(self, question: str, k: int = 8) -> Dict[str, Any]:
        """Build a 4-Layer Markdown Evidence Pack for AGY to reason over with verifiable citations."""
        t0 = time.perf_counter()
        ents = self.link_entities(question)
        passages = self.search(question, k=k, entity_ids=ents)
        cards = [self.entity_card(nid, top=8) for nid in ents[:4]]
        multi_hop = self.multi_hop_neighbors(ents[0], max_hops=2, limit=10) if ents else []
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

        lines = [
            f"# Universal GraphRAG — Evidence Pack for: {question}",
            f"_Retrieval latency: {elapsed_ms} ms | Matched entities: {len(cards)} | Passages: {len(passages)}_",
        ]
        if cards:
            lines.append("\n## Layer 1 & 2: Knowledge Graph Entities & Relations")
            for c in cards:
                if "error" in c:
                    continue
                lines.append(
                    f"- **{c['name']}** [`{c['type']}`]: {c['total_mentions']} mentions across {c['docs_present']} docs"
                )
                if c["top_cooccurring"]:
                    co_str = ", ".join(f"{x['name']}({x['weight']})" for x in c["top_cooccurring"][:6])
                    lines.append(f"  - Co-occurs with: {co_str}")
                for rel in c["semantic_relations"][:8]:
                    arrow = "→" if rel["dir"] == "out" else "←"
                    lines.append(f"  - `{rel['type']}` {arrow} **{rel['other']}** {rel['desc']}")
        if multi_hop:
            lines.append("\n## Layer 3: Multi-Hop Graph Paths (Recursive CTE)")
            for mh in multi_hop[:6]:
                lines.append(f"- (Hop {mh['hop']}) {mh['path_names']}")
        if passages:
            lines.append("\n## Layer 4: Verifiable Source Passages (BM25 + Weighted RRF)")
            for p in passages:
                lines.append(
                    f"### [Doc#{p['doc_id']}:Sec#{p['section_no']}:Chk#{p['chunk_no']} – {p['title']}] (score {p['score']})\n{p['text']}"
                )

        return {
            "question": question,
            "retrieval_ms": elapsed_ms,
            "entities": cards,
            "multi_hop_paths": multi_hop,
            "passages": passages,
            "markdown": "\n".join(lines),
        }
