"""
universal_graphrag/formula_eval.py
==================================
Dependency-free, deterministic Excel formula tokenizer, parser & evaluator.
Supports arithmetic, comparisons, cell/range refs, cross-sheet refs, defined names,
SUM, PRODUCT, SUBTOTAL(9/109), VLOOKUP(exact), IF, AVERAGE, MIN, MAX, ROUND, ABS, COUNT, COUNTA.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from openpyxl.utils import column_index_from_string, get_column_letter


class UnsupportedFormula(Exception):
    pass


class CircularRef(Exception):
    pass


_TOKEN = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<str>"(?:[^"]|"")*")
  | (?P<ref>(?:'(?:[^']|'')+'!|[A-Za-z_][\w\.]*!)?\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?)
  | (?P<num>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
  | (?P<op><>|<=|>=|[-+*/^=<>&(),%])
  | (?P<name>[A-Za-z_][\w\.]*)
    """,
    re.X,
)

_REF = re.compile(
    r"(?:(?P<sheet>'(?:[^']|'')+'|[A-Za-z_][\w\.]*)!)?\$?(?P<c1>[A-Z]{1,3})\$?(?P<r1>\d+)"
    r"(?::\$?(?P<c2>[A-Z]{1,3})\$?(?P<r2>\d+))?"
)


def tokenize(src: str) -> List[Tuple[str, str]]:
    out, pos = [], 0
    while pos < len(src):
        m = _TOKEN.match(src, pos)
        if not m:
            raise UnsupportedFormula(f"cannot tokenize at {pos}: {src[pos:pos+20]!r}")
        pos = m.end()
        kind = m.lastgroup
        if kind != "ws":
            out.append((kind, m.group()))
    return out


class Range:
    __slots__ = ("sheet", "c1", "r1", "c2", "r2")

    def __init__(self, sheet: str, c1: int, r1: int, c2: int, r2: int):
        self.sheet = sheet
        self.c1, self.r1 = min(c1, c2), min(r1, r2)
        self.c2, self.r2 = max(c1, c2), max(r1, r2)

    def cells(self):
        for r in range(self.r1, self.r2 + 1):
            for c in range(self.c1, self.c2 + 1):
                yield (self.sheet, f"{get_column_letter(c)}{r}")

    @property
    def is_single(self) -> bool:
        return self.c1 == self.c2 and self.r1 == self.r2


def parse_ref(text: str, default_sheet: str) -> Range:
    m = _REF.fullmatch(text)
    if not m:
        raise UnsupportedFormula(f"bad ref {text}")
    sheet = m.group("sheet")
    if sheet:
        sheet = sheet.strip("'").replace("''", "'")
    else:
        sheet = default_sheet
    c1 = column_index_from_string(m.group("c1"))
    r1 = int(m.group("r1"))
    c2 = column_index_from_string(m.group("c2")) if m.group("c2") else c1
    r2 = int(m.group("r2")) if m.group("r2") else r1
    return Range(sheet, c1, r1, c2, r2)


def _num(v: Any) -> float:
    if v is None or v == "":
        return 0.0
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v)
        except ValueError:
            raise UnsupportedFormula(f"#VALUE! non-numeric text in arithmetic: {v!r}")
    raise UnsupportedFormula(f"unsupported value type {type(v)}")


class FormulaEvaluator:
    """Evaluate Excel formulas over a {(sheet, coord): raw_value} map with memoisation."""

    def __init__(self, raw: Dict[Tuple[str, str], Any], names: Optional[Dict[str, str]] = None):
        self.raw = raw
        self.names = names or {}
        self.cache: Dict[Tuple[str, str], Any] = {}
        self._stack: set = set()

    def is_formula(self, key: Tuple[str, str]) -> bool:
        v = self.raw.get(key)
        return isinstance(v, str) and v.startswith("=")

    def value(self, key: Tuple[str, str]) -> Any:
        if key in self.cache:
            return self.cache[key]
        v = self.raw.get(key)
        if not (isinstance(v, str) and v.startswith("=")):
            return v
        if key in self._stack:
            raise CircularRef(str(key))
        self._stack.add(key)
        try:
            res = self.eval_formula(v[1:], key[0])
        finally:
            self._stack.discard(key)
        self.cache[key] = res
        return res

    def eval_formula(self, src: str, sheet: str) -> Any:
        saved = (getattr(self, "_toks", None), getattr(self, "_i", 0), getattr(self, "_sheet", None))
        self._toks = tokenize(src)
        self._i = 0
        self._sheet = sheet
        try:
            val = self._comparison()
            if self._i != len(self._toks):
                raise UnsupportedFormula(f"trailing tokens in {src!r}")
            return self._scalar(val)
        finally:
            self._toks, self._i, self._sheet = saved

    def _peek(self):
        return self._toks[self._i] if self._i < len(self._toks) else (None, None)

    def _take(self, expected: Optional[str] = None):
        tok = self._peek()
        if expected is not None and tok[1] != expected:
            raise UnsupportedFormula(f"expected {expected!r} got {tok!r}")
        self._i += 1
        return tok

    def _scalar(self, v):
        if isinstance(v, Range):
            if not v.is_single:
                raise UnsupportedFormula("range used as scalar")
            return self.value(next(v.cells()))
        return v

    def _comparison(self):
        left = self._additive()
        while self._peek()[1] in ("=", "<>", "<", ">", "<=", ">="):
            op = self._take()[1]
            right = self._additive()
            a, b = self._scalar(left), self._scalar(right)
            a = 0.0 if a is None else a
            b = 0.0 if b is None else b
            if (
                isinstance(a, (int, float))
                and not isinstance(a, bool)
                and isinstance(b, (int, float))
                and not isinstance(b, bool)
            ):
                a, b = float(f"{float(a):.15g}"), float(f"{float(b):.15g}")
            left = {"=": a == b, "<>": a != b, "<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[op]
        return left

    def _additive(self):
        left = self._term()
        while self._peek()[1] in ("+", "-"):
            op = self._take()[1]
            right = self._term()
            a, b = _num(self._scalar(left)), _num(self._scalar(right))
            left = a + b if op == "+" else a - b
        return left

    def _term(self):
        left = self._power()
        while self._peek()[1] in ("*", "/"):
            op = self._take()[1]
            right = self._power()
            a, b = _num(self._scalar(left)), _num(self._scalar(right))
            if op == "/" and b == 0:
                raise UnsupportedFormula("#DIV/0!")
            left = a * b if op == "*" else a / b
        return left

    def _power(self):
        left = self._unary()
        while self._peek()[1] == "^":
            self._take()
            right = self._unary()
            left = _num(self._scalar(left)) ** _num(self._scalar(right))
        return left

    def _unary(self):
        if self._peek()[1] in ("-", "+"):
            op = self._take()[1]
            v = _num(self._scalar(self._unary()))
            return -v if op == "-" else v
        return self._primary()

    def _primary(self):
        kind, text = self._peek()
        if kind == "num":
            self._take()
            return float(text)
        if kind == "str":
            self._take()
            return text[1:-1].replace('""', '"')
        if kind == "ref":
            self._take()
            return parse_ref(text, self._sheet)
        if text == "(":
            self._take()
            v = self._comparison()
            self._take(")")
            return v
        if kind == "name":
            self._take()
            if self._peek()[1] == "(":
                return self._call(text.upper())
            up = text.upper()
            if up in ("TRUE", "FALSE"):
                return up == "TRUE"
            if text in self.names:
                return parse_ref(self.names[text], self._sheet)
            raise UnsupportedFormula(f"unknown name {text}")
        raise UnsupportedFormula(f"unexpected token {text!r}")

    def _args(self) -> List[Any]:
        self._take("(")
        args = []
        if self._peek()[1] != ")":
            args.append(self._comparison())
            while self._peek()[1] == ",":
                self._take()
                args.append(self._comparison())
        self._take(")")
        return args

    def _iter_values(self, args, skip_subtotal: bool = False):
        for a in args:
            if isinstance(a, Range):
                for key in a.cells():
                    if skip_subtotal and self.is_formula(key) and "SUBTOTAL(" in self.raw[key].upper():
                        continue
                    yield self.value(key), True
            else:
                yield a, False

    def _call(self, fn: str):
        args = self._args()
        if fn == "SUM":
            return sum(
                float(v)
                for v, _ in self._iter_values(args)
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            )
        if fn == "AVERAGE":
            vals = [
                float(v)
                for v, _ in self._iter_values(args)
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            ]
            return sum(vals) / len(vals) if vals else 0.0
        if fn == "MIN":
            vals = [
                float(v)
                for v, _ in self._iter_values(args)
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            ]
            return min(vals) if vals else 0.0
        if fn == "MAX":
            vals = [
                float(v)
                for v, _ in self._iter_values(args)
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            ]
            return max(vals) if vals else 0.0
        if fn == "PRODUCT":
            vals = [
                float(v)
                for v, _ in self._iter_values(args)
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            ]
            if not vals:
                return 0.0
            p = 1.0
            for v in vals:
                p *= v
            return p
        if fn == "ROUND":
            val = _num(self._scalar(args[0]))
            digits = int(_num(self._scalar(args[1]))) if len(args) > 1 else 0
            return round(val, digits)
        if fn == "ABS":
            return abs(_num(self._scalar(args[0])))
        if fn == "IF":
            cond = bool(self._scalar(args[0]))
            t_val = self._scalar(args[1]) if len(args) > 1 else True
            f_val = self._scalar(args[2]) if len(args) > 2 else False
            return t_val if cond else f_val
        if fn == "COUNT":
            return float(
                sum(1 for v, _ in self._iter_values(args) if isinstance(v, (int, float)) and not isinstance(v, bool))
            )
        if fn == "COUNTA":
            return float(sum(1 for v, _ in self._iter_values(args) if v is not None and v != ""))
        if fn == "SUBTOTAL":
            code = int(_num(self._scalar(args[0])))
            if code not in (9, 109):
                raise UnsupportedFormula(f"SUBTOTAL({code}) not supported")
            return sum(
                float(v)
                for v, _ in self._iter_values(args[1:], skip_subtotal=True)
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            )
        if fn == "VLOOKUP":
            if len(args) < 3:
                raise UnsupportedFormula("VLOOKUP arity")
            needle = self._scalar(args[0])
            table: Range = args[1]
            col = int(_num(self._scalar(args[2])))
            exact = len(args) < 4 or not bool(
                _num(self._scalar(args[3])) if not isinstance(self._scalar(args[3]), bool) else self._scalar(args[3])
            )
            if not exact:
                raise UnsupportedFormula("approximate VLOOKUP not supported")
            norm = lambda x: x.strip().lower() if isinstance(x, str) else x
            for r in range(table.r1, table.r2 + 1):
                k = self.value((table.sheet, f"{get_column_letter(table.c1)}{r}"))
                if k is not None and norm(k) == norm(needle):
                    return self.value((table.sheet, f"{get_column_letter(table.c1 + col - 1)}{r}"))
            raise UnsupportedFormula(f"#N/A VLOOKUP {needle!r}")
        raise UnsupportedFormula(f"function {fn} not supported")
