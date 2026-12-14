"""Ejecucion del SQL traducido y escritura de los STORE."""
from __future__ import annotations

import duckdb
import os
import re
from .lexer import _literal


def run(sql: str) -> tuple[list[tuple], list[str]]:
    con = duckdb.connect()
    try:
        return con.execute(sql).fetchall(), [d[0] for d in con.execute(f"DESCRIBE ({sql})").fetchall()]
    finally:
        con.close()


def store_stem(text: str) -> str | None:
    """Nombre (sin extension) del primer destino de un STORE, o None si no hay."""
    m = re.search(r"\bSTORE\s+\[[^\]]+\]\s+INTO\s+\[([^\]]+)\]", text, re.IGNORECASE)
    return os.path.splitext(m.group(1).rsplit("/", 1)[-1])[0] if m else None


def write_csv(sql: str, path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    con = duckdb.connect()
    try:
        con.execute(f"COPY ({sql}) TO {_literal(path)} (FORMAT csv, HEADER)")
    finally:
        con.close()
