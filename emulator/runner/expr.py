"""Expresiones de Qlik a SQL: funciones conocidas y `IF`."""
from __future__ import annotations

import re
from .core import Unsupported, lit, q

_FUNCS = {"SubField": "split_part", "Upper": "upper", "Lower": "lower", "Trim": "trim", "Len": "length", "Left": "left",
          "Right": "right", "If": "if", "Floor": "floor", "Ceil": "ceil", "Round": "round", "Abs": "abs",
          "Fabs": "abs"}  # `Fabs` es la funcion de Qlik (medido 2026-12-12: la recarga con `Abs` falla en el tenant)


_TEXT_FUNCS = ("SubField", "Upper", "Lower", "Trim", "Len", "Left", "Right")


def _first_arg_end(s: str, i: int) -> int:
    """posicion del fin del primer argumento de la llamada que abre en s[i-1] == '(' (respeta comillas y parentesis anidados)"""
    depth, quote = 0, None
    for j in range(i, len(s)):
        ch = s[j]
        if quote:
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                return j
            depth -= 1
        elif ch == "," and depth == 0:
            return j
    return len(s)


def _cast_text_args(s: str) -> str:
    """Qlik acepta numeros en sus funciones de texto; DuckDB exige VARCHAR: envuelve el primer argumento en CAST"""
    for f in _TEXT_FUNCS:
        pos = 0
        while True:
            m = re.compile(rf"\b{f}\s*\(").search(s, pos)
            if not m:
                break
            end = _first_arg_end(s, m.end())
            s = f"{s[:m.end()]}CAST({s[m.end():end]} AS VARCHAR){s[end:]}"
            pos = m.end()
    return s


def qexpr(s: str) -> str:
    """expresion Qlik -> SQL DuckDB (subconjunto)"""
    s = re.sub(r"\[([^\]]+)\]", lambda m: q(m.group(1)), s)
    s = _cast_text_args(s)
    s = re.sub(r"IsNull\(([^()]*)\)", r"(\1 IS NULL)", s)
    for f in set(re.findall(r"([A-Za-z_]\w*)\s*\(", s)):
        if f in _FUNCS:
            s = re.sub(rf"\b{f}\s*\(", _FUNCS[f] + "(", s)
        elif f.lower() not in _FUNCS.values() and f not in ("split_part", "CAST"):
            raise Unsupported(f"funcion Qlik '{f}' no soportada en calculate-fields")
    return s.replace("&", "||")


def _cond(f: dict) -> str:
    col = q(f["columnName"])
    rhs = q(f["columnToCompareWith"]) if f["compareWith"] == "COLUMN" else lit(f["value"])
    op = f["operator"]
    simple = {"EQUAL": "=", "NOT_EQUAL": "<>", "GREATER": ">", "GREATER_OR_EQUAL": ">=", "LOWER": "<", "LOWER_OR_EQUAL": "<="}
    if op in simple:
        return f"({col} {simple[op]} {rhs})"
    if op == "IS_NOT_NULL":
        return f"({col} IS NOT NULL)"
    if op == "IS_NULL":
        return f"({col} IS NULL)"
    if op == "MATCH_REGEX":
        return f"regexp_matches(CAST({col} AS VARCHAR), {rhs})"
    if op == "CONTAINS":
        return f"(CAST({col} AS VARCHAR) LIKE '%' || {rhs} || '%')"
    raise Unsupported(f"filter operator {op}")
