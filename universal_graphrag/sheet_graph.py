"""
universal_graphrag/sheet_graph.py
=================================
Pillar 2B: Universal Tabular & Spreadsheet Formula Provenance GraphRAG Engine.
Generalizes `aec_graphrag/ingest/ctc_takeoff.py` and `verify/rule24_audit.py` to ANY Excel workbook
(Construction BoQ, Financial Statements, ERP Ledgers, Cost Models, Inventory Sheets).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import time
from collections import Counter
from typing import Any, Callable, Dict, List, Optional, Tuple

import openpyxl
from openpyxl.utils import get_column_letter

from .formula_eval import CircularRef, FormulaEvaluator, UnsupportedFormula, parse_ref
from .kernel import connect_db, fts_phrase

CELL_REF_RE = re.compile(
    r"(?:(?:'(?:[^']|'')+'|[A-Za-z_][\w\.]*)!)?\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?"
)
REL_TOL = 1e-6


def _same_value(a: Any, b: Any) -> bool:
    if a is None and (b is None or b == 0 or b == ""):
        return True
    if b is None and (a is None or a == 0 or a == ""):
        return True
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if a == b:
            return True
        denom = max(abs(float(a)), abs(float(b)), 1.0)
        return abs(float(a) - float(b)) / denom <= REL_TOL
    return str(a).strip() == str(b).strip()


class SheetGraphEngine:
    """Ingests Excel workbooks into a Cell/Row Provenance Graph and reconciles every formula."""

    def __init__(self, db_path: str, con: Optional[sqlite3.Connection] = None):
        self.db_path = db_path
        self.con = con if con is not None else connect_db(db_path)
        self._custom_auditors: List[Tuple[str, Callable[[sqlite3.Connection, int], List[Dict[str, Any]]]]] = []

    def register_audit_rule(
        self, rule_id: str, fn: Callable[[sqlite3.Connection, int], List[Dict[str, Any]]]
    ) -> None:
        """Register a custom domain audit function over an ingested workbook."""
        self._custom_auditors.append((rule_id, fn))

    def ingest_workbook(self, xlsx_path: str, run_builtin_audit: bool = True) -> Dict[str, Any]:
        """
        Load an Excel workbook, evaluate all formulas, reconcile against cached values,
        build row-level dependency graph (`sheet_edge`), and detect formula anomalies.
        """
        t0 = time.perf_counter()
        abs_path = os.path.abspath(xlsx_path)
        with open(abs_path, "rb") as f:
            sha = hashlib.sha256(f.read()).hexdigest()
        st = os.stat(abs_path)

        wb_f = openpyxl.load_workbook(abs_path, data_only=False)
        wb_v = openpyxl.load_workbook(abs_path, data_only=True)

        names: Dict[str, str] = {}
        for k, defn in wb_f.defined_names.items():
            if defn.attr_text and "!" in defn.attr_text and not defn.attr_text.startswith("#"):
                names[k] = defn.attr_text

        raw: Dict[Tuple[str, str], Any] = {}
        cached: Dict[Tuple[str, str], Any] = {}
        for sname in wb_f.sheetnames:
            ws_f, ws_v = wb_f[sname], wb_v[sname]
            for row in ws_f.iter_rows():
                for cell in row:
                    if cell.value is not None:
                        raw[(sname, cell.coordinate)] = cell.value
            for row in ws_v.iter_rows():
                for cell in row:
                    if cell.value is not None:
                        cached[(sname, cell.coordinate)] = cell.value

        ev = FormulaEvaluator(raw, names)
        status_counts: Counter = Counter()
        cell_rows: List[Tuple[Any, ...]] = []
        mismatches: List[Dict[str, Any]] = []

        cur = self.con.cursor()
        existing = cur.execute("SELECT file_id FROM sheet_file WHERE path = ?", (abs_path,)).fetchone()
        if existing:
            fid = int(existing["file_id"])
            for tbl in ("sheet_cell", "sheet_row", "sheet_edge", "sheet_audit_flag"):
                cur.execute(f"DELETE FROM {tbl} WHERE file_id = ?", (fid,))
            cur.execute("DELETE FROM sheet_fts WHERE CAST(file_id AS INTEGER) = ?", (fid,))
        else:
            cur.execute(
                "INSERT INTO sheet_file(path, sha256, size, mtime, ingested_at) VALUES (?, ?, ?, ?, ?)",
                (abs_path, sha, st.st_size, st.st_mtime, dt.datetime.now().isoformat(timespec="seconds")),
            )
            fid = int(cur.lastrowid)

        for (sname, coord), fval in raw.items():
            m_coord = re.match(r"^([A-Z]+)(\d+)$", coord)
            if not m_coord:
                continue
            col_l, row_i = m_coord.group(1), int(m_coord.group(2))
            cval = cached.get((sname, coord))
            if isinstance(fval, str) and fval.startswith("="):
                try:
                    rval = ev.value((sname, coord))
                    if cval is None:
                        status = "no_cache"
                    elif _same_value(rval, cval):
                        status = "match"
                    else:
                        status = "mismatch"
                        mismatches.append(
                            {"sheet": sname, "coord": coord, "formula": fval, "cached": cval, "recomputed": rval}
                        )
                except UnsupportedFormula as e:
                    rval, status = f"UNSUPPORTED:{e}", "unsupported"
                except CircularRef as e:
                    rval, status = f"CIRCULAR:{e}", "circular"
                status_counts[status] += 1
                cell_rows.append((fid, sname, coord, row_i, col_l, fval, repr(cval), repr(rval), status))
            else:
                cell_rows.append((fid, sname, coord, row_i, col_l, None, repr(cval), repr(fval), "literal"))

        cur.executemany(
            "INSERT INTO sheet_cell VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            cell_rows,
        )

        # Build sheet_row, sheet_fts, and sheet_edge
        row_records: List[Tuple[Any, ...]] = []
        fts_records: List[Tuple[Any, ...]] = []
        edge_records: List[Tuple[Any, ...]] = []

        for sname in wb_f.sheetnames:
            ws_f, ws_v = wb_f[sname], wb_v[sname]
            cur_section = ""
            for r_idx in range(1, ws_f.max_row + 1):
                texts: List[str] = []
                nums: Dict[str, float] = {}
                formulas: Dict[str, str] = {}
                for c_idx in range(1, min(ws_f.max_column + 1, 30)):
                    col_l = get_column_letter(c_idx)
                    fv = ws_f.cell(r_idx, c_idx).value
                    vv = ws_v.cell(r_idx, c_idx).value
                    if isinstance(fv, str) and fv.startswith("="):
                        formulas[col_l] = fv
                        # Parse single-cell references to build row-to-row provenance edges
                        for m_ref in CELL_REF_RE.finditer(fv[1:]):
                            try:
                                rng = parse_ref(m_ref.group(0), sname)
                                if rng.is_single and (rng.sheet != sname or rng.r1 != r_idx):
                                    edge_records.append(
                                        (
                                            fid,
                                            sname,
                                            r_idx,
                                            rng.sheet,
                                            rng.r1,
                                            f"REF_COL_{col_l}",
                                            f"{col_l}{r_idx}",
                                            fv,
                                        )
                                    )
                            except UnsupportedFormula:
                                pass
                    if isinstance(vv, (int, float)) and not isinstance(vv, bool):
                        nums[col_l] = float(vv)
                    elif isinstance(vv, str) and vv.strip():
                        texts.append(vv.strip())

                if not texts and not nums and not formulas:
                    continue

                desc = " | ".join(texts[:3])
                if texts and not nums and not formulas:
                    cur_section = texts[0][:120]

                total_val = list(nums.values())[-1] if nums else None
                row_records.append(
                    (
                        fid,
                        sname,
                        r_idx,
                        cur_section,
                        "",
                        desc,
                        "",
                        json.dumps(nums, ensure_ascii=False),
                        json.dumps(formulas, ensure_ascii=False),
                        total_val,
                        "",
                    )
                )
                fts_records.append(
                    (
                        fid,
                        sname,
                        r_idx,
                        cur_section,
                        "",
                        desc,
                        " ".join(f"{k}:{v}" for k, v in formulas.items()),
                    )
                )

        cur.executemany("INSERT INTO sheet_row VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", row_records)
        cur.executemany("INSERT INTO sheet_fts VALUES (?, ?, ?, ?, ?, ?, ?)", fts_records)
        cur.executemany("INSERT INTO sheet_edge VALUES (?, ?, ?, ?, ?, ?, ?, ?)", edge_records)

        # Built-in structural audit: detect SUM_OVER_SUBTOTAL and FORMULA_MISMATCH
        audit_flags: List[Dict[str, Any]] = []
        if run_builtin_audit:
            audit_flags.extend(self._run_structural_audit(wb_f, wb_v, sname_list=wb_f.sheetnames, mismatches=mismatches))
            for rule_id, auditor_fn in self._custom_auditors:
                audit_flags.extend(auditor_fn(self.con, fid))

            for fl in audit_flags:
                cur.execute(
                    "INSERT INTO sheet_audit_flag(file_id, rule_id, severity, sheet, row, coord, message, details_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        fid,
                        fl["rule_id"],
                        fl.get("severity", "HIGH"),
                        fl.get("sheet", ""),
                        int(fl.get("row", 0)),
                        fl.get("coord", ""),
                        fl["message"],
                        json.dumps(fl.get("details", {}), ensure_ascii=False),
                    ),
                )

        formulas_total = sum(status_counts.values())
        matched = status_counts["match"] + status_counts["no_cache"]
        match_rate = round(matched / max(1, formulas_total), 6)

        report = {
            "file_id": fid,
            "file": abs_path,
            "sha256": sha,
            "elapsed_seconds": round(time.perf_counter() - t0, 3),
            "formulas_total": formulas_total,
            "formula_status": dict(status_counts),
            "formula_match_rate": match_rate,
            "rows_indexed": len(row_records),
            "dependency_edges": len(edge_records),
            "audit_flags_count": len(audit_flags),
            "audit_flags": audit_flags[:50],
            "mismatches_sample": mismatches[:20],
        }

        cur.execute(
            "UPDATE sheet_file SET formulas_total=?, formulas_matched=?, formula_match_rate=?, summary_json=? WHERE file_id=?",
            (formulas_total, matched, match_rate, json.dumps(report, ensure_ascii=False), fid),
        )
        self.con.commit()
        return report

    def _run_structural_audit(
        self, wb_f: openpyxl.Workbook, wb_v: openpyxl.Workbook, sname_list: List[str], mismatches: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Detect universal spreadsheet errors: formula mismatches and SUM over sub-total rows."""
        flags: List[Dict[str, Any]] = []
        for m in mismatches:
            flags.append(
                {
                    "rule_id": "FORMULA_CACHE_MISMATCH",
                    "severity": "HIGH",
                    "sheet": m["sheet"],
                    "row": int(re.sub(r"^[A-Z]+", "", m["coord"])),
                    "coord": m["coord"],
                    "message": f"Formula {m['formula']} evaluated to {m['recomputed']} but cached value is {m['cached']}",
                    "details": m,
                }
            )

        sum_range_re = re.compile(r"^=SUM\(\s*\$?([A-Z]{1,3})\$?(\d+)\s*:\s*\$?([A-Z]{1,3})\$?(\d+)\s*\)$", re.I)
        for sname in sname_list:
            ws_f, ws_v = wb_f[sname], wb_v[sname]
            # Find all cells that themselves are SUM(...) ranges
            sum_cells: Dict[Tuple[str, int], Tuple[int, int, float]] = {}
            for row in ws_f.iter_rows():
                for cell in row:
                    fv = cell.value
                    if isinstance(fv, str):
                        m = sum_range_re.match(fv.strip())
                        if m and m.group(1).upper() == m.group(3).upper():
                            col_l = m.group(1).upper()
                            r1, r2 = int(m.group(2)), int(m.group(4))
                            v_num = ws_v[cell.coordinate].value
                            sum_cells[(col_l, cell.row)] = (
                                min(r1, r2),
                                max(r1, r2),
                                float(v_num) if isinstance(v_num, (int, float)) else 0.0,
                            )

            # Check if any SUM range encompasses another SUM cell in the same column
            for row in ws_f.iter_rows():
                for cell in row:
                    fv = cell.value
                    if isinstance(fv, str):
                        m = sum_range_re.match(fv.strip())
                        if m and m.group(1).upper() == m.group(3).upper():
                            target_col = m.group(1).upper()
                            r1, r2 = min(int(m.group(2)), int(m.group(4))), max(int(m.group(2)), int(m.group(4)))
                            nested_rows = [
                                sub_r
                                for (c_l, sub_r), (sr1, sr2, _) in sum_cells.items()
                                if c_l == target_col and r1 <= sub_r <= r2 and sub_r != cell.row
                            ]
                            if nested_rows:
                                dbl_val = sum(sum_cells[(target_col, sr)][2] for sr in nested_rows)
                                flags.append(
                                    {
                                        "rule_id": "SUM_OVER_SUBTOTAL",
                                        "severity": "CRITICAL",
                                        "sheet": sname,
                                        "row": cell.row,
                                        "coord": cell.coordinate,
                                        "message": (
                                            f"Cell {sname}!{cell.coordinate} ({fv}) spans subtotal rows {nested_rows}, "
                                            f"double-counting {dbl_val}"
                                        ),
                                        "details": {
                                            "formula": fv,
                                            "subtotal_rows": nested_rows,
                                            "double_counted": round(dbl_val, 6),
                                        },
                                    }
                                )
        return flags

    def search_rows(self, query: str, file_id: Optional[int] = None, limit: int = 15) -> List[Dict[str, Any]]:
        """Full-text search across spreadsheet rows with formula provenance."""
        toks = [fts_phrase(t) for t in re.findall(r"[^\W_]+", query) if len(t) > 1]
        if not toks:
            return []
        match_expr = " OR ".join(toks)
        sql = (
            "SELECT r.file_id, r.sheet, r.row, r.section_label, r.description, r.numeric_values_json, "
            "r.formulas_json, r.total_val FROM sheet_fts f "
            "JOIN sheet_row r ON r.file_id = CAST(f.file_id AS INTEGER) AND r.sheet = f.sheet AND r.row = CAST(f.row AS INTEGER) "
            "WHERE sheet_fts MATCH ?"
        )
        args: List[Any] = [match_expr]
        if file_id is not None:
            sql += " AND r.file_id = ?"
            args.append(file_id)
        sql += " ORDER BY bm25(sheet_fts) LIMIT ?"
        args.append(limit)
        try:
            rows = self.con.execute(sql, args).fetchall()
        except sqlite3.OperationalError:
            return []
        out = []
        for r in rows:
            d = dict(r)
            d["numeric_values"] = json.loads(d.pop("numeric_values_json") or "{}")
            d["formulas"] = json.loads(d.pop("formulas_json") or "{}")
            edges = self.con.execute(
                "SELECT dst_sheet, dst_row, relation, via_coord, formula FROM sheet_edge "
                "WHERE file_id=? AND src_sheet=? AND src_row=?",
                (r["file_id"], r["sheet"], r["row"]),
            ).fetchall()
            d["outgoing_edges"] = [dict(e) for e in edges]
            out.append(d)
        return out
