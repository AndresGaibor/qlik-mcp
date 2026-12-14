"""Traduccion de expresiones, funciones y WHERE a SQL de DuckDB."""
from __future__ import annotations

import re
from .lexer import _ident, _split_top

_AGG = r"\b(?:sum|avg|count|min|max)\s*\("


_FUNCS = {"floor": "floor(TRY_CAST({0} AS DOUBLE))", "ceil": "ceil(TRY_CAST({0} AS DOUBLE))",
          "abs": "abs(TRY_CAST({0} AS DOUBLE))",
          "upper": "upper({0})", "lower": "lower({0})", "len": "length({0})", "trim": "trim({0})", "year": "year({0})", "month": "month({0})",
          # verificado en el tenant (2026-11-23): Sum de solo nulos o de texto da 0; Avg de solo nulos da NULL
          "isnull": "({0} IS NULL)", "sum": "COALESCE(SUM(TRY_CAST({0} AS DOUBLE)), 0)",
          "avg": "AVG(TRY_CAST({0} AS DOUBLE))", "min": "MIN({0})",
          "max": "MAX({0})", "count": "COUNT({0})"}


_FMT_TOKENS = [("YYYY", "%Y"), ("YY", "%y"), ("MM", "%m"), ("DD", "%d"),
               ("hh", "%H"), ("mm", "%M"), ("ss", "%S"), ("M", "%m"), ("D", "%d")]

# funciones que `translate` sabe resolver (las de `_FUNCS` mas las que tienen rama propia);
# es la fuente de verdad que usa scripts/script_inventory.py para medir cobertura
KNOWN_FUNCTIONS = {"IF", "COALESCE", "PICK", "DATE", "TIMESTAMP", "NULL", "MATCHREGEX", "MATCHREGEXI"}
# implementadas segun la ayuda oficial (docs/Scripting/), pendientes de medir en el tenant:
# el resto de funciones conocidas ya se midio contra Qlik (ver 9 quater del documento de hallazgos)
DOCUMENTED_ONLY = {"PICK", "DATE", "TIMESTAMP", "NULL", "MATCHREGEX", "MATCHREGEXI"}


def _strftime(literal: str) -> str | None:
    """`'YYYY-MM-DD'` (ya como literal SQL) -> `'%Y-%m-%d'`; None si hay tokens que no conocemos."""
    m = re.fullmatch(r"'([^']*)'", literal)
    if not m:
        return None
    out, i, pat = "", 0, m.group(1)
    while i < len(pat):
        for token, repl in _FMT_TOKENS:
            if pat.startswith(token, i):
                out += repl
                i += len(token)
                break
        else:
            if pat[i] in "-/:., ":
                out += pat[i]
                i += 1
            else:
                return None
    return f"'{out}'"


def _call(e: str) -> tuple[str, str] | None:
    """(nombre, argumentos) si `e` es una sola llamada `Nombre(...)`, si no None."""
    m = re.fullmatch(r"([A-Za-z_]+)\s*\((.*)\)", e, re.DOTALL)
    if not m:
        return None
    depth = 0
    for ch in m.group(2):  # shortcut: parentesis dentro de textos cuentan, mejorar si aparece un caso real
        depth += (ch == "(") - (ch == ")")
        if depth < 0:
            return None
    return m.group(1).lower(), m.group(2)


_IDENT = r"[A-Za-z_][A-Za-z0-9_]*"  # campo sin corchetes (Qlik lo permite y los scripts de un nodo `script` lo usan)


_BINARY = [({"OR": "OR"}), ({"AND": "AND"}), ({"<>": "<>", "<=": "<=", ">=": ">=", "=": "=", "<": "<", ">": ">"}),
           ({"&": "&"}), ({"+": "+", "-": "-"}), ({"*": "*", "/": "/"})]


def _split_top_op(e: str, ops: dict[str, str]) -> tuple[str, str, str] | None:
    """(izquierda, operador, derecha) por el ULTIMO operador de `ops` fuera de parentesis, corchetes y comillas
    (asociatividad por la izquierda); None si no hay. `+` y `-` unarios no cuentan como operador."""
    depth, quote, hit, i = 0, "", None, 0
    while i < len(e):
        ch = e[i]
        if quote:
            quote = "" if ch == quote else quote  # '' (comilla escapada) cierra y reabre
        elif ch in "'\"":
            quote = ch
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif depth == 0:
            for op in sorted(ops, key=len, reverse=True):
                if e[i:i + len(op)].upper() != op:
                    continue
                before, after = e[:i].rstrip(), e[i + len(op):i + len(op) + 1]
                if op.isalpha() and (re.match(r"\w", e[i - 1:i]) or re.match(r"\w", after)):
                    continue  # OR/AND dentro de otra palabra
                if op in "+-" and (not before or before[-1] in "(,+-*/&<>="):
                    continue  # signo unario
                hit = i, op
                i += len(op) - 1
                break
        i += 1
    return (e[:hit[0]], hit[1], e[hit[0] + len(hit[1]):]) if hit else None


def _wrapped(e: str) -> bool:
    """True si el primer parentesis de `e` es el que se cierra en el ultimo caracter: `(a + b)` si, `(a) + (b)` no."""
    if not (e.startswith("(") and e.endswith(")")):
        return False
    depth = 0
    for k, ch in enumerate(e):
        depth += (ch == "(") - (ch == ")")
        if depth == 0 and k < len(e) - 1:
            return False
    return True


def _expr_sql(e: str) -> str | None:
    """Expresion de Qlik a SQL de DuckDB; None si no se reconoce."""
    e = e.strip()
    if m := re.fullmatch(r"\[([^\]]+)\]", e):
        return _ident(m.group(1))
    if re.fullmatch(r"-?\d+(?:\.\d+)?|'(?:[^']|'')*'", e):
        return e
    if re.fullmatch(_IDENT, e):
        return _ident(e)
    for ops in _BINARY:
        if sp := _split_top_op(e, ops):
            left, op, right = sp
            a, c = _expr_sql(left), _expr_sql(right)
            if a is None or c is None:
                return None
            if op == "&":  # en Qlik & trata NULL como texto vacio
                return f"concat({a}, {c})"
            return f"({a} {op} {c})"
    if _wrapped(e):
        return _expr_sql(e[1:-1])
    if call := _call(e):
        name, args = call
        if name == "count" and (md := re.match(r"DISTINCT\s+(.*)$", args, re.IGNORECASE | re.DOTALL)):
            inner = _expr_sql(md.group(1))
            return f"COUNT(DISTINCT {inner})" if inner else None
        if name == "null" and not args.strip():
            return "NULL"  # NULL() de Qlik
        parciales = [_expr_sql(x) for x in _split_top(args)]
        if not parciales or any(p is None for p in parciales):
            return None
        args_sql = [p for p in parciales if p is not None]
        if name == "if" and len(args_sql) == 3:
            return f"(CASE WHEN {args_sql[0]} THEN {args_sql[1]} ELSE {args_sql[2]} END)"
        if name == "coalesce":
            return f"coalesce({', '.join(args_sql)})"
        if name == "pick" and len(args_sql) >= 2:  # pick(n, e1, ..., eN): n-esima expresion
            n, values = args_sql[0], args_sql[1:]
            cases = " ".join(f"WHEN {n} = {i} THEN {v}" for i, v in enumerate(values[:-1], 1))
            return f"(CASE {cases} ELSE {values[-1]} END)"
        if name in ("date", "timestamp"):  # Date()/Timestamp() con el formato de Qlik
            # `Date(Floor([c]))` es lo que genera Qlik al convertir un campo: Floor sobre una fecha
            # de Qlik es la parte de fecha, y aqui las fechas ya son texto, asi que se usa [c] tal cual
            raw_first = _split_top(args)[0].strip() if args.strip() else ""
            auto = False
            if mf := re.fullmatch(r"Floor\s*\((.*)\)", raw_first, re.IGNORECASE | re.DOTALL):
                inner = _expr_sql(mf.group(1))
                if inner is None:
                    return None
                args_sql[0], auto = inner, True  # Qlik reconoce el formato del texto (medido)
            cast = "DATE" if name == "date" else "TIMESTAMP"
            value = args_sql[0]
            if auto:  # mismos formatos que runner._AUTO_DATES, medidos contra el tenant
                from ..runner import _AUTO_DATES

                value = "coalesce(" + ", ".join(f"CAST(try_strptime({args_sql[0]}, '{f}') AS {cast})" for f in _AUTO_DATES) + ")"
            else:
                value = f"CAST({args_sql[0]} AS {cast})"
            default = "'%Y-%m-%d'" if name == "date" else "'%Y-%m-%d %H:%M:%S'"
            if len(args_sql) == 1:
                return f"strftime({value}, {default})"
            fmt = _strftime(args_sql[1]) if len(args_sql) == 2 else None
            return f"strftime({value}, {fmt})" if fmt else None
        if name in ("matchregexi", "matchregex") and len(args_sql) == 2:  # el sufijo i = sin distinguir mayusculas
            flag = ", 'i'" if name == "matchregexi" else ""
            return f"regexp_matches(CAST({args_sql[0]} AS VARCHAR), {args_sql[1]}{flag})"
        t = _FUNCS.get(name)
        return t.format(*args_sql) if t and len(args_sql) == 1 else None
    if re.search(r"\b(?!AND\b|OR\b|NOT\b)[A-Za-z_]+\s*\(", e, re.IGNORECASE):
        return None  # llamada que no conocemos: no se deja pasar como SQL crudo
    return _where(e)


def _item(item: str) -> tuple[str, bool, str | None] | None:
    """Campo de un LOAD -> (sql, es_agregado, campo_origen | None); None si no se traduce."""
    s = item.strip()
    if s == "*":
        return "*", False, None
    m = re.fullmatch(rf"(.+?)\s+AS\s+(?:\[([^\]]+)\]|({_IDENT}))", s, re.IGNORECASE | re.DOTALL)
    expr, alias = (m.group(1), m.group(2) or m.group(3)) if m else (s, None)
    sql = _expr_sql(expr)
    src = re.fullmatch(rf"\[([^\]]+)\]|({_IDENT})", expr.strip())
    if sql is None or (alias is None and not src):
        return None
    return (f"{sql} AS {_ident(alias)}" if alias else sql), bool(re.search(_AGG, expr, re.IGNORECASE)), \
        ((src.group(1) or src.group(2)) if src else None)


def _where(cond: str) -> str | None:
    if not re.fullmatch(r"[\s\[\]A-Za-z0-9_ÁÉÍÓÚÜÑáéíóúüñ.,'\"<>=!()%*+-]+", cond):
        return None
    sql = re.sub(r"\[([^\]]+)\]", lambda m: _ident(m.group(1)), cond)
    sql = re.sub(r"\b(AND|OR|NOT)\b", lambda m: m.group(1).upper(), sql, flags=re.IGNORECASE)
    return sql
