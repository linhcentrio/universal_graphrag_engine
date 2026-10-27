"""
universal_graphrag/rule_auditor.py
==================================
Domain-Agnostic Tabular Rule Auditor & Provenance Verification Engine.
Refactored from `aec_graphrag/verify/rule24_audit.py` and `aec_graphrag/ingest/ctc_takeoff.py`.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List, Optional, Set

from .kernel import connect_db


class TabularRuleAuditor:
    """Executes deterministic mathematical and structural audits on ingested `sheet_row` and `sheet_cell` tables."""

    def __init__(self, db_path: str, con: Optional[sqlite3.Connection] = None):
        self.db_path = db_path
        self.con = con if con is not None else connect_db(db_path)

    def run_audit(
        self,
        file_id: Optional[int] = None,
        rules_config: Optional[Dict[str, Any]] = None,
        persist_flags: bool = True,
    ) -> Dict[str, Any]:
        """Run all configured audit checks on `file_id` (or the latest ingested workbook if `None`)."""
        cfg = rules_config or {}
        cur = self.con.cursor()
        if file_id is None:
            row = cur.execute("SELECT file_id, path FROM sheet_file ORDER BY file_id DESC LIMIT 1").fetchone()
            if not row:
                return {"status": "no_workbook", "flags": []}
            file_id = int(row["file_id"])
            file_path = row["path"]
        else:
            row = cur.execute("SELECT path FROM sheet_file WHERE file_id = ?", (file_id,)).fetchone()
            file_path = row["path"] if row else f"file_id:{file_id}"

        rows = cur.execute(
            "SELECT * FROM sheet_row WHERE file_id = ? ORDER BY sheet, row", (file_id,)
        ).fetchall()
        existing_flags = cur.execute(
            "SELECT sheet, row, coord, rule_id, severity, message, details_json "
            "FROM sheet_audit_flag WHERE file_id = ? AND rule_id IN ('SUM_OVER_SUBTOTAL', 'FORMULA_CACHE_MISMATCH')",
            (file_id,),
        ).fetchall()

        flags: List[Dict[str, Any]] = [
            {
                "sheet": r["sheet"],
                "row": r["row"],
                "coord": r["coord"],
                "rule_id": r["rule_id"],
                "severity": r["severity"],
                "message": r["message"],
                "details": json.loads(r["details_json"]) if r["details_json"] else {},
            }
            for r in existing_flags
        ]

        deduct_kws = [k.lower() for k in cfg.get("deduction_keywords", ["trừ", "khấu trừ", "deduct", "discount", "giảm trừ"])]
        allowed_factors: Optional[Set[float]] = (
            {float(x) for x in cfg["allowed_deduction_factors"]}
            if "allowed_deduction_factors" in cfg
            else None
        )
        factor_col = cfg.get("factor_column", "G")
        req_formula_cols: List[str] = cfg.get("require_formula_cols", [])
        req_formula_sections: List[str] = [s.lower() for s in cfg.get("require_formula_sections", [])]

        total_positive_sum = 0.0
        companion_sum = 0.0
        companion_kw = (cfg.get("companion_section_keyword") or "").lower()

        for r in rows:
            sheet = r["sheet"]
            rnum = int(r["row"])
            sec = (r["section_label"] or "").strip()
            desc = (r["description"] or "").strip()
            sec_lower = sec.lower()
            desc_lower = desc.lower()
            total_val = r["total_val"]
            nums = json.loads(r["numeric_values_json"]) if r["numeric_values_json"] else {}
            formulas = json.loads(r["formulas_json"]) if r["formulas_json"] else {}
            factor = nums.get(factor_col)

            if isinstance(total_val, (int, float)) and total_val > 0:
                total_positive_sum += float(total_val)
                if companion_kw and (companion_kw in sec_lower or companion_kw in desc_lower):
                    companion_sum += float(total_val)

            is_deduction = any(k in sec_lower or desc_lower.startswith(k) for k in deduct_kws)
            if is_deduction:
                if isinstance(total_val, (int, float)) and total_val > 0 and (factor is None or factor > 0):
                    flags.append({
                        "sheet": sheet,
                        "row": rnum,
                        "coord": f"Row {rnum}",
                        "rule_id": "POSITIVE_UNDER_DEDUCTION",
                        "severity": "HIGH",
                        "message": f"Deduction row {rnum} ('{desc}') has positive factor/total ({total_val}).",
                        "details": {"row": rnum, "section": sec, "description": desc, "factor": factor, "total_val": total_val},
                    })
                elif allowed_factors is not None and factor is not None and round(float(factor), 4) not in allowed_factors:
                    flags.append({
                        "sheet": sheet,
                        "row": rnum,
                        "coord": f"{factor_col}{rnum}",
                        "rule_id": "ABNORMAL_DEDUCTION_FACTOR",
                        "severity": "MEDIUM",
                        "message": f"Deduction row {rnum} ('{desc}') has factor={factor} outside allowed {sorted(allowed_factors)}.",
                        "details": {"row": rnum, "section": sec, "description": desc, "factor": factor, "allowed": sorted(allowed_factors)},
                    })

            if req_formula_cols:
                in_target_sec = (not req_formula_sections) or any(s in sec_lower for s in req_formula_sections)
                if in_target_sec and not is_deduction:
                    for col_let in req_formula_cols:
                        if col_let in nums and col_let not in formulas:
                            flags.append({
                                "sheet": sheet,
                                "row": rnum,
                                "coord": f"{col_let}{rnum}",
                                "rule_id": "STATIC_VALUE_INSTEAD_OF_FORMULA",
                                "severity": "MEDIUM",
                                "message": f"Cell {sheet}!{col_let}{rnum} ('{desc}') uses static number instead of explicit formula.",
                                "details": {"row": rnum, "col": col_let, "section": sec, "description": desc},
                            })

        companion_ratio = (companion_sum / total_positive_sum) if (companion_kw and total_positive_sum > 0) else None
        if companion_ratio is not None and "companion_ratio_bounds" in cfg:
            lo_b, hi_b = cfg["companion_ratio_bounds"]
            if not (lo_b <= companion_ratio <= hi_b):
                flags.append({
                    "sheet": "ALL",
                    "row": 0,
                    "coord": "WORKBOOK",
                    "rule_id": "COMPANION_RATIO_OUT_OF_BOUNDS",
                    "severity": "MEDIUM",
                    "message": f"Companion ratio for '{companion_kw}' is {companion_ratio:.4f} (expected [{lo_b}, {hi_b}]).",
                    "details": {"companion_sum": round(companion_sum, 4), "total_positive_sum": round(total_positive_sum, 4), "ratio": round(companion_ratio, 4)},
                })

        if persist_flags:
            cur.execute(
                "DELETE FROM sheet_audit_flag WHERE file_id = ? AND rule_id NOT IN ('SUM_OVER_SUBTOTAL', 'FORMULA_CACHE_MISMATCH')",
                (file_id,),
            )
            for fl in flags:
                if fl["rule_id"] in ("SUM_OVER_SUBTOTAL", "FORMULA_CACHE_MISMATCH"):
                    continue
                cur.execute(
                    "INSERT INTO sheet_audit_flag(file_id, rule_id, severity, sheet, row, coord, message, details_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        file_id,
                        fl["rule_id"],
                        fl["severity"],
                        fl["sheet"],
                        int(fl["row"]),
                        fl["coord"],
                        fl["message"],
                        json.dumps(fl["details"], ensure_ascii=False),
                    ),
                )
            self.con.commit()

        return {
            "file_id": file_id,
            "path": file_path,
            "total_rows_audited": len(rows),
            "total_flags": len(flags),
            "companion_ratio": round(companion_ratio, 4) if companion_ratio is not None else None,
            "flags": flags,
        }
