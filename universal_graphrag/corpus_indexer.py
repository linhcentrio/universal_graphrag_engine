"""
universal_graphrag/corpus_indexer.py
====================================
Pillar 1: Universal Multi-Directory Scanner, Incremental Sync & 3-Tier AI Training Corpus Curating Engine.
Refactored from:
  - `build_deep_aec_index.py` & `complete_deep_aec_index.py` (Multi-root recursive traversal)
  - `curate_ai_construction_corpus.py` (Noise filtering & 3-Tier AI Training Curation)
  - `lightrag/kg/file_fingerprint.py` (Incremental sync via `ingest_state` mtime + size tracking)
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sqlite3
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from .kernel import connect_db, fold

PROFILES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "profiles")


def load_domain_profile(profile_name_or_path: str = "general_software") -> Dict[str, Any]:
    """Load a domain profile by built-in name or JSON file path."""
    if os.path.isfile(profile_name_or_path):
        with open(profile_name_or_path, "r", encoding="utf-8") as f:
            return json.load(f)
    candidate = os.path.join(PROFILES_DIR, f"{profile_name_or_path}.json")
    if os.path.isfile(candidate):
        with open(candidate, "r", encoding="utf-8") as f:
            return json.load(f)
    raise FileNotFoundError(
        f"Domain profile '{profile_name_or_path}' not found at {candidate} or as file path."
    )


def _fast_sha256(path: str, max_bytes: int = 2 * 1024 * 1024) -> str:
    """Compute SHA-256 of up to the first 2MB + file size for fast incremental fingerprinting."""
    h = hashlib.sha256()
    try:
        st = os.stat(path)
        h.update(str(st.st_size).encode("utf-8"))
        with open(path, "rb") as f:
            h.update(f.read(max_bytes))
    except OSError:
        pass
    return h.hexdigest()


class CorpusIndexer:
    """Scans directories with incremental fingerprint sync and curates clean 3-Tier AI training corpora."""

    def __init__(
        self,
        db_path: str,
        profile: str | Dict[str, Any] = "general_software",
        con: Optional[sqlite3.Connection] = None,
    ):
        self.db_path = db_path
        self.con = con if con is not None else connect_db(db_path)
        self.profile = load_domain_profile(profile) if isinstance(profile, str) else profile

    def classify_file(self, rel_path: str, file_name: str, file_ext: str) -> Tuple[str, str, str, int, List[str]]:
        """
        Classify a file according to the loaded DomainProfile.
        Returns: (ai_tier, task_domain, fine_tune_purpose, is_clean_asset, tags)
        """
        ext = (file_ext or "").lower()
        rel_fold = fold(rel_path)
        name_fold = fold(file_name)
        combined_lower = f"{rel_path.lower()} {file_name.lower()}"
        combined_fold = f"{rel_fold} {name_fold}"

        excl_exts = {e.lower() for e in self.profile.get("excluded_extensions", [])}
        excl_kws = [k.lower() for k in self.profile.get("excluded_keywords", [])]

        # 1. Check exclusions
        if ext in excl_exts or any(k in combined_lower or fold(k) in combined_fold for k in excl_kws):
            return ("excluded_noise", "excluded_noise", "None (Excluded Noise)", 0, ["excluded_noise"])

        # 2. Match Task Domain
        matched_domain = self.profile.get("default_task_domain", "general_domain")
        tags: List[str] = []
        for td in self.profile.get("task_domains", []):
            td_name = td["name"]
            kws = [k.lower() for k in td.get("keywords", [])]
            if any(k in combined_lower or fold(k) in combined_fold for k in kws):
                if matched_domain == self.profile.get("default_task_domain", "general_domain"):
                    matched_domain = td_name
                tags.append(td_name)

        # 3. Determine AI Tier & Purpose
        tiers_cfg = self.profile.get("tier_extensions", {})
        t1_exts = {e.lower() for e in tiers_cfg.get("tier1_gold_text_tabular", [])}
        t2_exts = {e.lower() for e in tiers_cfg.get("tier2_domain_binary_ground_truth", [])}
        t3_exts = {e.lower() for e in tiers_cfg.get("tier3_reference_archive_media", [])}

        if ext in t1_exts:
            tier = "tier1_gold_text_tabular"
            if ext in {".xlsx", ".xls", ".xlsm", ".csv", ".json", ".parquet"}:
                purpose = "Structured Ground Truth & Few-Shot Tabular Prompt"
                tags.append("tabular_numeric")
            elif ext in {".py", ".rs", ".go", ".ts", ".js", ".sql", ".sh", ".lsp", ".cs"}:
                purpose = "Code LLM & Autonomous Agent Tool Calling"
                tags.append("source_code")
            else:
                purpose = "LLM Pretrain / SFT Domain Knowledge & Semantic RAG"
                tags.append("document_spec")
        elif ext in t2_exts:
            tier = "tier2_domain_binary_ground_truth"
            purpose = "Domain Binary / Spatial / Model Ground Truth"
            tags.append("domain_binary")
        elif ext in t3_exts:
            tier = "tier3_reference_archive_media"
            purpose = "Reference Archive & Media (Pending ASR / Extraction)"
            tags.append("reference_media")
        else:
            tier = "tier3_reference_archive_media"
            purpose = "General Reference Asset"
            tags.append("other_asset")

        return (tier, matched_domain, purpose, 1, tags)

    def scan_and_curate(
        self,
        targets: List[Dict[str, Any]],
        manifest_out: Optional[str] = None,
        clear_existing: bool = False,
    ) -> Dict[str, Any]:
        """
        Scan multiple directory targets with incremental sync (`ingest_state`) and curate into
        `raw_corpus_index` and `ai_training_corpus`.
        Each target dict: {"category": "01_docs", "path": "/abs/path", "max_depth": 10, "skip_dirs": [...]}
        """
        t0 = time.perf_counter()
        cur = self.con.cursor()
        if clear_existing:
            cur.execute("DELETE FROM ingest_state;")
            cur.execute("DELETE FROM raw_corpus_index;")
            cur.execute("DELETE FROM ai_training_corpus;")
            self.con.commit()

        # Load existing ingest_state for incremental diff
        known_state: Dict[str, Tuple[int, float, str]] = {
            r["abs_path"]: (r["file_size"], r["mtime"], r["status"])
            for r in cur.execute("SELECT abs_path, file_size, mtime, status FROM ingest_state")
        }

        default_skip: Set[str] = set(self.profile.get("skip_dirs", [".git", "__pycache__", ".venv", "node_modules"]))
        domain_id = self.profile.get("domain_id", "general")
        now_iso = dt.datetime.now().isoformat(timespec="seconds")

        raw_batch: List[Tuple[Any, ...]] = []
        curated_batch: List[Tuple[Any, ...]] = []
        state_batch: List[Tuple[Any, ...]] = []
        seen_paths: Set[str] = set()
        new_or_modified = 0
        unchanged = 0

        def process_single_file(cat: str, root_p: str, rel_p: str, abs_p: str, fname: str) -> None:
            nonlocal new_or_modified, unchanged
            seen_paths.add(abs_p)
            ext = os.path.splitext(fname)[1].lower()
            try:
                st = os.stat(abs_p)
                fsize, fmtime = st.st_size, st.st_mtime
            except OSError:
                return

            prev = known_state.get(abs_p)
            if prev is not None and prev[0] == fsize and abs(prev[1] - fmtime) < 1e-4 and prev[2] == "active":
                unchanged += 1
                return

            new_or_modified += 1
            digest = _fast_sha256(abs_p)
            tier, tdomain, purpose, is_clean, tags = self.classify_file(rel_p, fname, ext)
            raw_batch.append((cat, root_p, rel_p, abs_p, fname, ext, fsize, 0, fmtime, ",".join(tags)))
            curated_batch.append((None, domain_id, cat, rel_p, abs_p, fname, ext, fsize, tier, tdomain, purpose, is_clean))
            state_batch.append((abs_p, fsize, fmtime, digest, "active", now_iso))

            if len(raw_batch) >= 1000:
                self._flush_batches(cur, raw_batch, curated_batch, state_batch)

        target_roots: List[str] = []
        for spec in targets:
            cat = spec.get("category", "default")
            root_path = os.path.abspath(spec["path"])
            target_roots.append(root_path)
            max_depth = int(spec.get("max_depth", 10))
            skip_dirs = default_skip | set(spec.get("skip_dirs", []))

            if not os.path.exists(root_path):
                continue

            if os.path.isfile(root_path):
                fname = os.path.basename(root_path)
                process_single_file(cat, os.path.dirname(root_path), fname, root_path, fname)
                continue

            root_depth = root_path.rstrip(os.sep).count(os.sep)
            for dirpath, dirnames, filenames in os.walk(root_path):
                current_depth = dirpath.count(os.sep) - root_depth
                dirnames[:] = [
                    d for d in dirnames
                    if d not in skip_dirs and not d.startswith(".git") and current_depth < max_depth
                ]
                for fname in filenames:
                    abs_p = os.path.join(dirpath, fname)
                    rel_p = os.path.relpath(abs_p, root_path)
                    process_single_file(cat, root_path, rel_p, abs_p, fname)

        if raw_batch:
            self._flush_batches(cur, raw_batch, curated_batch, state_batch)

        # Detect deleted files under scanned target roots
        deleted_count = 0
        for old_path, (_, _, old_status) in known_state.items():
            if old_status == "active" and old_path not in seen_paths:
                if any(old_path.startswith(tr) for tr in target_roots):
                    cur.execute("UPDATE ingest_state SET status='deleted', last_synced_at=? WHERE abs_path=?", (now_iso, old_path))
                    cur.execute("DELETE FROM ai_training_corpus WHERE abs_path=?", (old_path,))
                    deleted_count += 1

        self.con.commit()

        summary = self.get_manifest(elapsed_sec=round(time.perf_counter() - t0, 3))
        summary["incremental_sync"] = {
            "new_or_modified": new_or_modified,
            "unchanged": unchanged,
            "deleted": deleted_count,
        }
        if manifest_out:
            os.makedirs(os.path.dirname(os.path.abspath(manifest_out)) or ".", exist_ok=True)
            with open(manifest_out, "w", encoding="utf-8") as f:
                json.dump(summary, f, ensure_ascii=False, indent=2)
        return summary

    def _flush_batches(
        self,
        cur: sqlite3.Cursor,
        raw_batch: List[Tuple],
        curated_batch: List[Tuple],
        state_batch: List[Tuple],
    ) -> None:
        cur.executemany(
            """
            INSERT OR REPLACE INTO raw_corpus_index
            (category, root_path, relative_path, abs_path, file_name, file_ext, file_size, is_dir, mtime, tags)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            raw_batch,
        )
        cur.executemany(
            """
            INSERT OR REPLACE INTO ai_training_corpus
            (original_id, domain_id, category, relative_path, abs_path, file_name, file_ext, file_size,
             ai_tier, task_domain, fine_tune_purpose, is_clean_asset)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            curated_batch,
        )
        cur.executemany(
            """
            INSERT OR REPLACE INTO ingest_state
            (abs_path, file_size, mtime, sha256, status, last_synced_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            state_batch,
        )
        raw_batch.clear()
        curated_batch.clear()
        state_batch.clear()

    def get_manifest(self, elapsed_sec: float = 0.0) -> Dict[str, Any]:
        """Compute exact corpus statistics from `ai_training_corpus`."""
        cur = self.con.cursor()
        total = cur.execute("SELECT COUNT(*) FROM ai_training_corpus").fetchone()[0]
        clean = cur.execute("SELECT COUNT(*) FROM ai_training_corpus WHERE is_clean_asset = 1").fetchone()[0]
        excluded = total - clean

        tiers = {}
        for r in cur.execute(
            "SELECT ai_tier, COUNT(*) AS cnt, ROUND(COALESCE(SUM(file_size),0)/(1024.0*1024.0), 3) AS mb "
            "FROM ai_training_corpus GROUP BY ai_tier"
        ):
            tiers[r["ai_tier"]] = {"count": r["cnt"], "size_mb": r["mb"]}

        domains = {}
        for r in cur.execute(
            "SELECT task_domain, COUNT(*) AS cnt, ROUND(COALESCE(SUM(file_size),0)/(1024.0*1024.0), 3) AS mb "
            "FROM ai_training_corpus WHERE is_clean_asset = 1 GROUP BY task_domain"
        ):
            domains[r["task_domain"]] = {"count": r["cnt"], "size_mb": r["mb"]}

        return {
            "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
            "domain_id": self.profile.get("domain_id", "general"),
            "domain_name": self.profile.get("domain_name", "General"),
            "elapsed_seconds": elapsed_sec,
            "total_files_evaluated": total,
            "total_clean_assets": clean,
            "total_excluded_noise": excluded,
            "tiers": tiers,
            "task_domains": domains,
        }

    def query_corpus(
        self,
        keyword: Optional[str] = None,
        ai_tier: Optional[str] = None,
        task_domain: Optional[str] = None,
        extensions: Optional[List[str]] = None,
        limit: int = 25,
    ) -> List[Dict[str, Any]]:
        """Fast SQL query (< 10ms) over curated training assets."""
        sql = (
            "SELECT id, domain_id, category, relative_path, abs_path, file_name, file_ext, "
            "file_size, ai_tier, task_domain, fine_tune_purpose "
            "FROM ai_training_corpus WHERE is_clean_asset = 1"
        )
        args: List[Any] = []
        if ai_tier:
            sql += " AND ai_tier = ?"
            args.append(ai_tier)
        if task_domain:
            sql += " AND task_domain = ?"
            args.append(task_domain)
        if extensions:
            placeholders = ",".join("?" for _ in extensions)
            sql += f" AND file_ext IN ({placeholders})"
            args.extend(e.lower() if e.startswith(".") else f".{e.lower()}" for e in extensions)
        if keyword:
            sql += " AND (LOWER(file_name) LIKE ? OR LOWER(relative_path) LIKE ?)"
            kw = f"%{keyword.lower()}%"
            args.extend([kw, kw])
        sql += " ORDER BY file_size DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self.con.execute(sql, args).fetchall()]
