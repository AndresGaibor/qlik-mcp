"""Traductor del subconjunto de Qlik script que generan los Data Flows.

Cubre `LOAD [DISTINCT] campos [AS alias] FROM [lib://conexion/archivo.csv] (...)
[WHERE condiciones]`, con `STORE` y `DROP TABLE` ignorados (el emulador escribe sus
propias salidas). Cualquier otra construccion se marca como no traducible."""
from __future__ import annotations

from .lexer import _UNSUPPORTED, split_statements, _split_top, _ident, _literal
from .expr import DOCUMENTED_ONLY, KNOWN_FUNCTIONS, _AGG, _FUNCS, _FMT_TOKENS, _strftime, _call, _IDENT, _BINARY, _split_top_op, _wrapped, _expr_sql, _item, _where
from .load import _source_file, _reader, _HEAD, _JOINS, _with, _columns, _load, translate
from .output import run, store_stem, write_csv

__all__ = ['DOCUMENTED_ONLY', 'KNOWN_FUNCTIONS', '_AGG', '_BINARY', '_FMT_TOKENS', '_FUNCS', '_HEAD', '_IDENT', '_JOINS', '_UNSUPPORTED', '_call', '_columns', '_expr_sql', '_ident', '_item', '_literal', '_load', '_reader', '_source_file', '_split_top', '_split_top_op', '_strftime', '_where', '_with', '_wrapped', 'run', 'split_statements', 'store_stem', 'translate', 'write_csv']
