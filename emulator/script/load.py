"""Traduccion de `LOAD ... FROM ... [WHERE]`, joins y el script completo."""
from __future__ import annotations

import duckdb
import os
import re
from .expr import _item, _where
from .lexer import _ident, _literal, _split_top, split_statements


def _source_file(path: str) -> str | None:
    name = path.rsplit("/", 1)[-1]
    return name if name.lower().endswith(".csv") else None


def _reader(path: str) -> str | None:
    """read_csv con los textos recortados, como hace Qlik; None si no se puede leer."""
    if not os.path.exists(path):
        return None
    con = duckdb.connect()
    try:
        desc = con.execute(f"DESCRIBE SELECT * FROM read_csv({_literal(path)}, header=true)").fetchall()
    except duckdb.Error:
        return None
    finally:
        con.close()
    base = f"read_csv({_literal(path)}, header=true)"
    # como Qlik: textos recortados y celda vacia = texto vacio (cuenta como valor), no NULL
    trims = [f"coalesce(trim({_ident(r[0])}), '') AS {_ident(r[0])}" for r in desc if r[1].split("(")[0] == "VARCHAR"]
    return f"(SELECT * REPLACE ({', '.join(trims)}) FROM {base})" if trims else base


_HEAD = re.compile(
    r"(?:\[(?P<name>[^\]]+)\]:\s*)?(?:NOCONCATENATE\s+)?"
    r"(?:(?P<kind>LEFT|INNER|RIGHT|OUTER)?\s*JOIN\s*\(\s*\[(?P<jt>[^\]]+)\]\s*\)\s*)?"
    r"LOAD\s+(?P<distinct>DISTINCT\s+)?(?P<body>.*)$", re.IGNORECASE | re.DOTALL)


_JOINS = {None: "FULL", "LEFT": "LEFT", "INNER": "INNER", "RIGHT": "RIGHT", "OUTER": "FULL"}  # JOIN sin tipo = outer en Qlik


def _with(ctes: list[tuple[str, str]]) -> str:
    return "WITH " + ", ".join(f"{_ident(n)} AS ({q})" for n, q in ctes) + " " if ctes else ""


def _columns(ctes: list[tuple[str, str]], sql: str) -> list[str]:
    con = duckdb.connect()
    try:
        return [r[0] for r in con.execute(f"DESCRIBE {_with(ctes)}SELECT * FROM ({sql})").fetchall()]
    finally:
        con.close()


def _load(m: re.Match, cur: dict, data_dir: str, reasons: list[str]) -> str | None:
    """SELECT de un LOAD ... (FROM csv | RESIDENT) [WHERE] [GROUP BY]; None si no se traduce."""
    body = m.group("body")
    mx = re.search(r"\bFROM\s+\[([^\]]+)\]\s*(\([^)]*\))?|\bRESIDENT\s+\[([^\]]+)\]", body, re.IGNORECASE)
    if not mx:
        reasons.append("LOAD sin FROM ni RESIDENT")
        return None
    items = []
    for raw in _split_top(body[:mx.start()]):
        it = _item(raw)
        if it is None:
            reasons.append(f"campo no soportado: {raw[:40]}")
            return None
        items.append(it)
    if mx.group(3):
        if mx.group(3) not in cur:
            reasons.append(f"RESIDENT de una tabla desconocida: {mx.group(3)}")
            return None
        source = _ident(cur[mx.group(3)])
    else:
        name = _source_file(mx.group(1))
        if name is None:
            reasons.append(f"origen no soportado (solo .csv): {mx.group(1)}")
            return None
        lector = _reader(os.path.join(data_dir, name))
        if lector is None:
            reasons.append(f"no se pudo leer el CSV: {name}")
            return None
        source = lector
    rest = body[mx.end():].strip()
    group = None
    if mg := re.search(r"\bGROUP\s+BY\b(.*)$", rest, re.IGNORECASE | re.DOTALL):
        group, rest = [k.strip() for k in _split_top(mg.group(1).strip())], rest[:mg.start()].strip()
    where = ""
    if mw := re.fullmatch(r"WHERE\b(.*)", rest, re.IGNORECASE | re.DOTALL):
        cond = _where(mw.group(1).strip())
        if cond is None:
            reasons.append(f"WHERE no soportado: {mw.group(1).strip()[:40]}")
            return None
        where = f" WHERE {cond}"
    elif rest:
        reasons.append(f"clausula no soportada: {rest[:40]}")
        return None
    tail = ""
    has_agg = any(a for _, a, _ in items)
    if group is not None or has_agg:
        keys = [mk.group(1) for k in (group or []) if (mk := re.fullmatch(r"\[([^\]]+)\]", k))]
        if group is None or len(keys) != len(group):
            reasons.append("agregacion sin GROUP BY de campos simples")
            return None
        free = [src or sql for sql, agg, src in items if not agg and src not in keys]
        if free:
            reasons.append(f"campo fuera del GROUP BY: {free[0]}")
            return None
        tail = " GROUP BY " + ", ".join(_ident(k) for k in keys)
    return (f"SELECT {'DISTINCT ' if m.group('distinct') else ''}{', '.join(i[0] for i in items)} "
            f"FROM {source}{where}{tail}")


def translate(text: str, data_dir: str) -> tuple[str | None, list[str]]:
    """Devuelve (SQL, motivos). SQL es None si el script no es traducible.

    Cada sentencia con nombre es una tabla (un CTE); `JOIN([T])` la reemplaza por el join;
    el resultado es la tabla del STORE o, sin STORE, la ultima. shortcut: un solo destino y sin
    autoconcatenacion de LOADs con los mismos campos, mejorar si aparecen flujos que los usen.
    """
    ctes: list[tuple[str, str]] = []  # (id del CTE, SELECT)
    cur: dict[str, str] = {}  # nombre de tabla -> id del CTE vigente
    stored: list[str] = []
    reasons: list[str] = []
    last = ""
    for bruto in split_statements(text):
        st = re.sub(r"(?m)^\s*//.*$", "", bruto).strip()
        mh = re.match(r"[A-Za-z_]+", st)
        head = mh.group(0).upper() if mh else ""
        if head == "THROW":
            reasons.append("el flujo se declara invalido (throw)")
            continue
        if ms := re.match(r"STORE\s+\[([^\]]+)\]", st, re.IGNORECASE):
            stored.append(ms.group(1))
            continue
        if head in ("SET", "TRACE", "DROP", "NOCONCATENATE"):
            continue
        m = _HEAD.match(st)
        if not m:
            reasons.append(f"sentencia no soportada: {st.splitlines()[0][:60]}")
            continue
        sel = _load(m, cur, data_dir, reasons)
        if sel is None:
            continue
        if m.group("jt"):
            t = m.group("jt")
            if t not in cur:
                reasons.append(f"JOIN sobre una tabla desconocida: {t}")
                continue
            try:
                right = _columns(ctes, sel)
                common = [c for c in _columns(ctes, f"SELECT * FROM {_ident(cur[t])}") if c in right]
            except duckdb.Error as e:  # campo inexistente, tipo incompatible, CSV ilegible
                reasons.append(f"no se pudo resolver los campos del join sobre {t}: {str(e).splitlines()[0][:80]}")
                continue
            if not common:
                reasons.append(f"join sin campos en comun: {t}")
                continue
            sel = (f"SELECT * FROM {_ident(cur[t])} {_JOINS[m.group('kind') and m.group('kind').upper()]} JOIN "
                   f"({sel}) AS j USING ({', '.join(_ident(c) for c in common)})")
            name = t
        else:
            name = m.group("name") or f"_load{len(ctes) + 1}"
        cte = f"{name}~{len(ctes)}"
        ctes.append((cte, sel))
        cur[name] = cte
        last = name  # el orden del diccionario no sirve: un JOIN reasigna una clave existente
    if reasons:
        return None, reasons
    if not ctes:
        return None, ["el script no carga ninguna tabla"]
    dests = set(stored) or {last}
    if len(dests) != 1 or next(iter(dests)) not in cur:
        return None, [f"el traductor produce un solo SQL; destinos: {', '.join(sorted(dests))}"]
    return f"{_with(ctes)}SELECT * FROM {_ident(cur[next(iter(dests))])}", []
